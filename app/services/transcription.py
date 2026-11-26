from collections.abc import Callable
from contextlib import closing
import logging
import math
from pathlib import Path
from typing import BinaryIO, TYPE_CHECKING

from app.config import Settings
from app.errors import AppError
from app.models.api import (
    JobStatus, ModelSize, TranscriptSegment, TranscribedFile, TranscriptionOptions,
)
from app.services.media import AUDIO_RATE, audio_chunks, media_metadata

if TYPE_CHECKING:
    from faster_whisper import WhisperModel


MODEL_FILES = ("config.json", "model.bin", "tokenizer.json")


class TranscriptionService:
    def __init__(self, settings: Settings, logger: logging.Logger):
        self.settings = settings
        self.logger = logger
        self.active_size: ModelSize | None = None
        self.active_model: WhisperModel | None = None

    def model_directory(self, size: ModelSize) -> Path:
        return self.settings.models_dir.resolve() / size.value

    def installed_models(self) -> list[ModelSize]:
        return [size for size in ModelSize if self.is_installed(size)]

    def is_installed(self, size: ModelSize) -> bool:
        directory = self.model_directory(size)
        return all((directory / filename).is_file() for filename in MODEL_FILES)

    def load_model(self, size: ModelSize) -> "WhisperModel":
        if not self.is_installed(size):
            raise AppError(409, "model_unavailable", f"Install the multilingual {size.value.title()} model locally first")
        if self.active_size == size and self.active_model is not None:
            return self.active_model

        from faster_whisper import WhisperModel

        self.active_size = self.active_model = None
        try:
            model = WhisperModel(
                str(self.model_directory(size)), device="cpu", compute_type="int8",
                cpu_threads=self.settings.cpu_threads, local_files_only=True,
            )
        except (OSError, RuntimeError, ValueError):
            self.logger.exception("Could not load the local %s model", size.value)
            raise AppError(500, "model_load_failed", "The local model could not be loaded") from None
        if not model.model.is_multilingual:
            raise AppError(409, "model_not_multilingual", "Install a multilingual model in this model directory")
        self.active_size, self.active_model = size, model
        return model

    def transcribe_file(
        self, model: "WhisperModel", options: TranscriptionOptions,
        source: BinaryIO, filename: str | None, size: int,
        check_cancel: Callable[[], None], report: Callable[[JobStatus, int, int | None], None],
    ) -> TranscribedFile:
        media = media_metadata(filename, size)
        language = None if options.language == "auto" else options.language
        probability = None
        duration_ms = 0
        estimated_ms = None
        processed_ms = 0
        segments: list[TranscriptSegment] = []

        def report_duration(total_ms: int | None) -> None:
            nonlocal estimated_ms
            estimated_ms = total_ms
            report(JobStatus.DECODING, 0, total_ms)

        with closing(audio_chunks(
            source, media, self.settings.audio_chunk_seconds, self.settings.max_audio_seconds,
            check_cancel, report_duration,
        )) as chunks:
            for chunk in chunks:
                check_cancel()
                offset = chunk.start_sample / AUDIO_RATE
                duration_ms = round((chunk.start_sample + chunk.samples.size) * 1000 / AUDIO_RATE)
                report(JobStatus.TRANSCRIBING, processed_ms, estimated_ms)
                found, info = model.transcribe(
                    chunk.samples, language=language, task=options.task.value, vad_filter=True,
                )
                for segment in found:
                    check_cancel()
                    text = segment.text.strip()
                    if not text or not (math.isfinite(segment.start) and math.isfinite(segment.end)):
                        continue
                    if language is None:
                        language, probability = info.language, info.language_probability
                    minimum = segments[-1].end_ms if segments else 0
                    start = max(minimum, round(offset * 1000), round((offset + segment.start) * 1000))
                    end = min(duration_ms, round((offset + segment.end) * 1000))
                    if end > start:
                        segments.append(TranscriptSegment(start_ms=start, end_ms=end, text=text))
                        processed_ms = max(processed_ms, end)
                        report(JobStatus.TRANSCRIBING, processed_ms, estimated_ms)
                processed_ms = duration_ms
                report(JobStatus.TRANSCRIBING, processed_ms, estimated_ms)
        check_cancel()

        return TranscribedFile(
            media=media, duration_ms=duration_ms, source_language=language,
            language_probability=probability, segments=segments,
        )
