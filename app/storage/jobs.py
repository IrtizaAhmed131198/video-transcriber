from datetime import UTC, datetime
from pathlib import Path
import sqlite3
from uuid import UUID

from app.errors import AppError
from app.models.api import (
    FailedFile, HistoryBatch, JobHistory, JobSnapshot, JobStatus, JobSummary, TranscriptEdits,
    TranscriptSegment, TranscribedFile, TranscriptionOptions, ValidatedMedia,
)
from app.services.transcripts import apply_edits, completed_transcript


SCHEMA = """
BEGIN;
CREATE TABLE batches (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);
CREATE TABLE jobs (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES batches(id),
    position INTEGER NOT NULL,
    filename TEXT NOT NULL,
    created_at TEXT NOT NULL,
    finished_at TEXT,
    model TEXT NOT NULL,
    task TEXT NOT NULL,
    language TEXT NOT NULL,
    status TEXT NOT NULL,
    progress INTEGER DEFAULT 0,
    processed_ms INTEGER NOT NULL DEFAULT 0,
    error_code TEXT,
    error_message TEXT,
    size_bytes INTEGER,
    extension TEXT,
    duration_ms INTEGER,
    source_language TEXT,
    language_probability REAL,
    revision INTEGER,
    UNIQUE(batch_id, position)
);
CREATE TABLE segments (
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    start_ms INTEGER NOT NULL,
    end_ms INTEGER NOT NULL,
    text TEXT NOT NULL,
    PRIMARY KEY(job_id, position)
);
CREATE INDEX batches_newest ON batches(created_at DESC, id DESC);
PRAGMA user_version = 1;
COMMIT;
"""


class JobStore:
    def __init__(self, path: Path):
        self.connection = sqlite3.connect(path, timeout=1)
        self.connection.row_factory = sqlite3.Row
        try:
            self.connection.execute("PRAGMA foreign_keys = ON")
            self.connection.execute("PRAGMA journal_mode = WAL")
            version = self.connection.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                self.connection.executescript(SCHEMA)
            elif version != 1:
                raise RuntimeError(f"Unsupported job database schema version {version}")
        except BaseException:
            self.connection.close()
            raise

    def close(self) -> None:
        self.connection.close()

    def interrupt_unfinished(self) -> int:
        with self.connection:
            cursor = self.connection.execute("""
                UPDATE jobs SET status = 'failed', finished_at = ?, error_code = 'interrupted',
                  error_message = 'The server stopped before transcription finished. Upload the file again to retry.'
                WHERE status IN ('queued', 'loading', 'decoding', 'transcribing', 'cancelling')
            """, (datetime.now(UTC).isoformat(),))
        return cursor.rowcount

    def add_batch(self, batch_id: UUID, jobs: list[JobSnapshot]) -> None:
        with self.connection:
            self.connection.execute("INSERT INTO batches VALUES (?, ?)", (str(batch_id), jobs[0].created_at.isoformat()))
            self.connection.executemany("""
                INSERT INTO jobs (id, batch_id, position, filename, created_at, finished_at, model, task, language,
                                  status, error_code, error_message)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, [
                (str(job.id), str(batch_id), index, job.filename, job.created_at.isoformat(),
                 job.finished_at.isoformat() if job.finished_at else None, job.options.model, job.options.task,
                 job.options.language, job.status, job.error.code if job.error else None,
                 job.error.message if job.error else None)
                for index, job in enumerate(jobs)
            ])

    @staticmethod
    def summary(row: sqlite3.Row) -> JobSummary:
        return JobSummary(
            id=row["id"], batch_id=row["batch_id"], filename=row["filename"],
            created_at=row["created_at"], finished_at=row["finished_at"],
            options=TranscriptionOptions(model=row["model"], task=row["task"], language=row["language"]),
            status=row["status"], progress=row["progress"],
            processed_ms=row["processed_ms"],
            error=FailedFile(code=row["error_code"], message=row["error_message"]) if row["error_code"] else None,
        )

    def get(self, identifier: UUID) -> JobSnapshot:
        row = self.connection.execute("SELECT * FROM jobs WHERE id = ?", (str(identifier),)).fetchone()
        if row is None:
            raise AppError(404, "job_not_found", "Transcription job not found")
        summary = self.summary(row)
        result = summary.error
        if summary.status == JobStatus.COMPLETED:
            segments = self.connection.execute(
                "SELECT start_ms, end_ms, text FROM segments WHERE job_id = ? ORDER BY position", (str(identifier),)
            )
            result = TranscribedFile(
                media=ValidatedMedia(filename=row["filename"], size_bytes=row["size_bytes"], extension=row["extension"]),
                duration_ms=row["duration_ms"], source_language=row["source_language"],
                language_probability=row["language_probability"], revision=row["revision"],
                segments=[TranscriptSegment(**dict(segment)) for segment in segments],
            )
        return JobSnapshot(**summary.model_dump(), result=result)

    def history(self, limit: int, offset: int) -> JobHistory:
        rows = self.connection.execute("""
            SELECT id, created_at FROM batches ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?
        """, (limit + 1, offset)).fetchall()
        batches = {row["id"]: HistoryBatch(id=row["id"], created_at=row["created_at"], jobs=[]) for row in rows[:limit]}
        if batches:
            placeholders = ",".join("?" for _ in batches)
            jobs = self.connection.execute(
                f"SELECT * FROM jobs WHERE batch_id IN ({placeholders}) ORDER BY batch_id, position", tuple(batches)
            )
            for job in jobs:
                batches[job["batch_id"]].jobs.append(self.summary(job))
        return JobHistory(batches=list(batches.values()), next_offset=offset + limit if len(rows) > limit else None)

    def finish(self, job: JobSnapshot) -> None:
        result = job.result if isinstance(job.result, TranscribedFile) else None
        identifier = str(job.id)
        with self.connection:
            self.connection.execute("""
                UPDATE jobs SET status = ?, finished_at = ?, progress = ?, processed_ms = ?, error_code = ?, error_message = ?,
                  size_bytes = ?, extension = ?, duration_ms = ?, source_language = ?, language_probability = ?, revision = ?
                WHERE id = ?
            """, (
                job.status, job.finished_at.isoformat(), job.progress, job.processed_ms, job.error.code if job.error else None,
                job.error.message if job.error else None, result.media.size_bytes if result else None,
                result.media.extension if result else None, result.duration_ms if result else None,
                result.source_language if result else None, result.language_probability if result else None,
                result.revision if result else None, identifier,
            ))
            if result is not None:
                self.connection.executemany("INSERT INTO segments VALUES (?, ?, ?, ?, ?)", [
                    (identifier, index, segment.start_ms, segment.end_ms, segment.text)
                    for index, segment in enumerate(result.segments)
                ])

    def edit(self, identifier: UUID, changes: TranscriptEdits) -> TranscribedFile:
        with self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            job = self.get(identifier)
            previous = completed_transcript(job)
            updated = apply_edits(job, changes)
            if updated.revision != previous.revision:
                self.connection.executemany("UPDATE segments SET text = ? WHERE job_id = ? AND position = ?", [
                    (updated.segments[edit.index].text, str(identifier), edit.index) for edit in changes.edits
                ])
                self.connection.execute("UPDATE jobs SET revision = ? WHERE id = ?", (updated.revision, str(identifier)))
        return updated
