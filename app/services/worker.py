import logging
from multiprocessing.connection import Connection
import os
from pathlib import Path
from time import monotonic

from app.config import Settings
from app.errors import AppError
from app.models.api import FailedFile, JobStatus
from app.services.transcription import TranscriptionService


class Cancelled(Exception):
    pass


def worker_main(connection: Connection, cancelled, settings: Settings) -> None:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    logger = logging.getLogger("video_transcriber.worker")
    service = TranscriptionService(settings, logger)

    def check_cancel() -> None:
        if cancelled.is_set():
            raise Cancelled

    with connection:
        while True:
            try:
                path, filename, size, options = connection.recv()
            except EOFError:
                return
            last_report = 0.0
            last_status = None

            def report(status: JobStatus, processed: int, total: int | None) -> None:
                nonlocal last_report, last_status
                now = monotonic()
                if status != last_status or now - last_report >= 0.2:
                    connection.send(("progress", (status, processed, total)))
                    last_status, last_report = status, now

            try:
                check_cancel()
                report(JobStatus.LOADING, 0, None)
                model = service.load_model(options.model)
                check_cancel()
                report(JobStatus.DECODING, 0, None)
                with Path(path).open("rb") as source:
                    result = service.transcribe_file(model, options, source, filename, size, check_cancel, report)
            except Cancelled:
                connection.send(("cancelled", None))
            except AppError as error:
                connection.send(("result", FailedFile(code=error.code, message=error.message)))
            except Exception:
                logger.exception("Background transcription failed")
                connection.send(("result", FailedFile(code="inference_failed", message="Local transcription failed")))
            else:
                connection.send(("result", result))
