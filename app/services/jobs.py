import asyncio
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
import logging
import multiprocessing
import os
from pathlib import Path
import re
import shutil
import sqlite3
from time import monotonic
from uuid import UUID, uuid4

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from app.config import Settings
from app.errors import AppError
from app.models.api import FailedFile, JobHistory, JobSnapshot, JobStatus, JobSummary, TranscribedFile, TranscriptionOptions
from app.services.media import media_metadata
from app.services.transcription import TranscriptionService
from app.services.worker import worker_main
from app.storage.jobs import JobStore


TERMINAL = frozenset({JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED})
STAGED_NAME = re.compile(r"[0-9a-f]{32}\.upload")
MAX_UNSAVED_FAILURES = 64


@dataclass
class Job:
    snapshot: JobSnapshot
    size: int = 0
    path: Path | None = None
    done: asyncio.Event = field(default_factory=asyncio.Event)
    cancel_deadline: float | None = None


class JobManager:
    def __init__(self, settings: Settings, logger: logging.Logger):
        self.settings = settings
        self.logger = logger
        self.staging = settings.data_dir.resolve() / "staging"
        self.transcription = TranscriptionService(settings, logger)
        self.context = multiprocessing.get_context("spawn")
        self.pending: deque[Job] = deque()
        self.jobs: dict[UUID, Job] = {}
        self.unsaved_failures: deque[UUID] = deque()
        self.running: Job | None = None
        self.reserved = 0
        self.closing = False
        self.ready = asyncio.Event()
        self.task: asyncio.Task | None = None
        self.process = self.connection = self.cancel_signal = None
        self.directory_lock = None
        self.store: JobStore | None = None

    async def start(self) -> None:
        self.staging.mkdir(parents=True, exist_ok=True)
        self.directory_lock = (self.staging.parent / "jobs.lock").open("a+b")
        try:
            if os.name == "nt":
                import msvcrt

                self.directory_lock.seek(0)
                msvcrt.locking(self.directory_lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.directory_lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            self.directory_lock.close()
            raise RuntimeError("Could not lock the job directory. Check whether another server is using it.") from error
        try:
            self.store = JobStore(self.staging.parent / "transcriber.sqlite3")
            count = self.store.interrupt_unfinished()
            if count:
                self.logger.info("Marked %s unfinished transcript jobs as interrupted", count)
            for path in self.staging.iterdir():
                if STAGED_NAME.fullmatch(path.name) and (path.is_file() or path.is_symlink()):
                    self.remove_file(path)
        except BaseException:
            if self.store is not None:
                self.store.close()
            self.directory_lock.close()
            raise
        self.task = asyncio.create_task(self.supervise())

    async def stop(self) -> None:
        self.closing = True
        while self.pending:
            self.finish(self.pending.popleft(), JobStatus.CANCELLED)
        if self.running is not None:
            self.cancel(self.running.snapshot.id)
        self.ready.set()
        try:
            if self.task is not None:
                await self.task
        finally:
            if self.store is not None:
                self.store.close()
            if self.directory_lock is not None:
                self.directory_lock.close()

    async def submit(self, options: TranscriptionOptions, uploads: list[UploadFile]) -> list[Job]:
        if not self.transcription.is_installed(options.model):
            raise AppError(409, "model_unavailable", f"Install the multilingual {options.model.value.title()} model locally first")
        needed = self.reserved + len(self.pending) + int(self.running is not None) + len(uploads)
        if self.closing or needed > self.settings.max_pending_jobs:
            raise AppError(409, "queue_full", "The transcription queue is full. Try again after some jobs finish")
        self.reserved += len(uploads)
        batch_id = uuid4()
        try:
            jobs = await run_in_threadpool(self.stage_uploads, batch_id, options, uploads)
        finally:
            self.reserved -= len(uploads)
        try:
            self.store.add_batch(batch_id, [job.snapshot for job in jobs])
        except sqlite3.Error:
            for job in jobs:
                self.remove_file(job.path)
            self.logger.exception("Could not save batch %s", batch_id)
            raise AppError(503, "storage_unavailable", "The local job database could not save this batch") from None
        for job in jobs:
            if job.snapshot.status == JobStatus.FAILED:
                job.done.set()
                continue
            self.jobs[job.snapshot.id] = job
            if self.closing:
                self.finish(job, JobStatus.CANCELLED)
            else:
                self.pending.append(job)
        self.ready.set()
        return jobs

    def stage_uploads(self, batch_id: UUID, options: TranscriptionOptions, uploads: list[UploadFile]) -> list[Job]:
        jobs = []
        try:
            for upload in uploads:
                identifier = uuid4()
                try:
                    media = media_metadata(upload.filename, upload.size or 0)
                except AppError as error:
                    failure = FailedFile(code=error.code, message=error.message)
                    job = Job(JobSnapshot(
                        id=identifier, batch_id=batch_id, filename="Rejected upload", options=options,
                        status=JobStatus.FAILED, finished_at=datetime.now(UTC), error=failure, result=failure,
                    ))
                    jobs.append(job)
                    continue
                path = self.staging / f"{identifier.hex}.upload"
                with path.open("xb") as target:
                    jobs.append(Job(
                        JobSnapshot(id=identifier, batch_id=batch_id, filename=media.filename, options=options),
                        size=media.size_bytes, path=path,
                    ))
                    shutil.copyfileobj(upload.file, target, length=256 * 1024)
        except OSError as error:
            for job in jobs:
                self.remove_file(job.path)
            self.logger.error("Could not stage uploaded media (%s)", type(error).__name__)
            raise AppError(507, "staging_failed", "Could not save the temporary media. Check available disk space") from None
        return jobs

    def get(self, identifier: UUID) -> JobSnapshot:
        job = self.jobs.get(identifier)
        return job.snapshot if job is not None else self.store.get(identifier)

    def history(self, limit: int, offset: int) -> JobHistory:
        page = self.store.history(limit, offset)
        for batch in page.batches:
            batch.jobs = [
                JobSummary(**self.jobs[job.id].snapshot.model_dump(exclude={"result"}))
                if job.id in self.jobs else job for job in batch.jobs
            ]
        return page

    def cancel(self, identifier: UUID) -> JobSnapshot:
        job = self.jobs.get(identifier)
        if job is None:
            return self.store.get(identifier)
        if job.snapshot.status == JobStatus.QUEUED:
            self.pending.remove(job)
            self.finish(job, JobStatus.CANCELLED)
        elif job.snapshot.status not in TERMINAL and job.cancel_deadline is None:
            job.snapshot.status = JobStatus.CANCELLING
            job.cancel_deadline = monotonic() + self.settings.cancel_grace_seconds
            if self.cancel_signal is not None:
                self.cancel_signal.set()
        return job.snapshot

    def remove_file(self, path: Path | None) -> None:
        if path is not None:
            try:
                path.unlink(missing_ok=True)
            except OSError as error:
                self.logger.warning("Could not remove staged media %s (%s)", path.name, type(error).__name__)

    def finish(self, job: Job, status: JobStatus, result: TranscribedFile | FailedFile | None = None) -> None:
        update = {
            "status": status, "result": result, "finished_at": datetime.now(UTC),
            "error": result if isinstance(result, FailedFile) else None,
        }
        if isinstance(result, TranscribedFile):
            update.update(progress=100, processed_ms=result.duration_ms)
        job.snapshot = job.snapshot.model_copy(update=update)
        try:
            self.store.finish(job.snapshot)
        except sqlite3.Error:
            self.logger.exception("Could not save terminal state for job %s", job.snapshot.id)
            failure = FailedFile(code="storage_unavailable", message="The local job database could not save the result")
            job.snapshot = job.snapshot.model_copy(update={
                "status": JobStatus.FAILED, "progress": None, "error": failure, "result": failure,
            })
            self.unsaved_failures.append(job.snapshot.id)
            if len(self.unsaved_failures) > MAX_UNSAVED_FAILURES:
                self.jobs.pop(self.unsaved_failures.popleft(), None)
        else:
            self.jobs.pop(job.snapshot.id, None)
        self.remove_file(job.path)
        job.done.set()
        self.logger.info("Job %s %s", job.snapshot.id, job.snapshot.status.value)

    def ensure_worker(self) -> None:
        if self.process is not None:
            return
        parent, child = self.context.Pipe()
        try:
            self.cancel_signal = self.context.Event()
            process = self.context.Process(target=worker_main, args=(child, self.cancel_signal, self.settings), daemon=True)
            process.start()
            self.process, self.connection = process, parent
        except BaseException:
            parent.close()
            raise
        finally:
            child.close()

    async def stop_worker(self, force: bool = False) -> None:
        process, connection = self.process, self.connection
        self.process = self.connection = self.cancel_signal = None
        if connection is not None:
            connection.close()
        if process is not None:
            if not force:
                await asyncio.to_thread(process.join, 0.25)
            if process.is_alive():
                process.terminate()
                await asyncio.to_thread(process.join, 1)
            if process.is_alive():
                process.kill()
                await asyncio.to_thread(process.join)
            process.close()

    async def supervise(self) -> None:
        try:
            while not self.closing:
                if not self.pending:
                    self.ready.clear()
                    await self.ready.wait()
                    continue
                job = self.pending.popleft()
                self.running = job
                job.snapshot.status = JobStatus.LOADING
                job.snapshot.progress = None
                try:
                    await self.run_job(job)
                except Exception:
                    self.logger.exception("Worker stopped while processing %s", job.snapshot.id)
                    await self.stop_worker(force=True)
                    if job.cancel_deadline is not None:
                        self.finish(job, JobStatus.CANCELLED)
                    else:
                        self.finish(job, JobStatus.FAILED, FailedFile(code="worker_stopped", message="The transcription worker stopped unexpectedly"))
                finally:
                    self.running = None
        finally:
            await self.stop_worker()

    async def run_job(self, job: Job) -> None:
        if self.process is not None and not self.process.is_alive():
            await self.stop_worker(force=True)
        if job.cancel_deadline is not None:
            self.finish(job, JobStatus.CANCELLED)
            return
        self.ensure_worker()
        self.cancel_signal.clear()
        self.connection.send((job.path, job.snapshot.filename, job.size, job.snapshot.options))

        while True:
            if job.cancel_deadline is not None and monotonic() >= job.cancel_deadline:
                await self.stop_worker(force=True)
                self.finish(job, JobStatus.CANCELLED)
                return
            if self.connection.poll():
                kind, payload = await asyncio.to_thread(self.connection.recv)
                if kind == "progress" and job.cancel_deadline is None:
                    status, processed, total = payload
                    job.snapshot.status = status
                    job.snapshot.processed_ms = max(job.snapshot.processed_ms, processed)
                    if total is not None:
                        progress = min(99, 100 * processed // total)
                        job.snapshot.progress = max(job.snapshot.progress or 0, progress)
                elif kind in {"result", "cancelled"}:
                    if job.cancel_deadline is not None or kind == "cancelled":
                        self.finish(job, JobStatus.CANCELLED)
                    else:
                        status = JobStatus.COMPLETED if isinstance(payload, TranscribedFile) else JobStatus.FAILED
                        self.finish(job, status, payload)
                    return
            elif not self.process.is_alive():
                raise RuntimeError("Transcription process exited")
            else:
                await asyncio.sleep(0.05)
