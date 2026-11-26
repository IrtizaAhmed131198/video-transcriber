from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal
from unicodedata import category
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class ModelSize(StrEnum):
    TINY = "tiny"
    BASE = "base"
    SMALL = "small"
    MEDIUM = "medium"


class Task(StrEnum):
    TRANSCRIBE = "transcribe"
    TRANSLATE = "translate"


# Source language codes supported by the multilingual Whisper checkpoints.
LANGUAGE_CODES = frozenset("""
af am ar as az ba be bg bn bo br bs ca cs cy da de el en es et eu fa fi fo fr
gl gu ha haw he hi hr ht hu hy id is it ja jw ka kk km kn ko la lb ln lo lt lv
mg mi mk ml mn mr ms mt my ne nl nn no oc pa pl ps pt ro ru sa sd si sk sl sn
so sq sr su sv sw ta te tg th tk tl tr tt uk ur uz vi yi yo zh
""".split())


class TranscriptionOptions(BaseModel):
    model: ModelSize = ModelSize.BASE
    task: Task = Task.TRANSCRIBE
    language: str = "auto"

    @field_validator("language")
    @classmethod
    def validate_source_language(cls, value: str) -> str:
        if value != "auto" and value not in LANGUAGE_CODES:
            raise ValueError("Use auto or a supported Whisper source language code")
        return value


class ValidatedMedia(BaseModel):
    filename: str
    size_bytes: int
    extension: str


class UploadValidation(BaseModel):
    options: TranscriptionOptions
    files: list[ValidatedMedia]


class UploadOptions(BaseModel):
    extensions: list[str]
    languages: list[str]
    models: list[ModelSize]
    installed_models: list[ModelSize]
    max_file_bytes: int
    max_request_bytes: int
    max_batch_files: int


class TranscriptSegment(BaseModel):
    start_ms: int
    end_ms: int
    text: str


class TranscribedFile(BaseModel):
    status: Literal["completed"] = "completed"
    media: ValidatedMedia
    duration_ms: int
    source_language: str | None
    language_probability: float | None
    segments: list[TranscriptSegment]
    revision: int = 1


class SegmentEdit(BaseModel, extra="forbid"):
    index: int = Field(ge=0, strict=True)
    text: str = Field(max_length=5000)

    @field_validator("text")
    @classmethod
    def normalize_text(cls, value: str) -> str:
        if any(category(char) in {"Cc", "Cs"} and char not in "\n\r\t" for char in value):
            raise ValueError("Transcript text contains an unsupported control character")
        return value.replace("\r\n", "\n").replace("\r", "\n")


class TranscriptEdits(BaseModel, extra="forbid"):
    revision: int = Field(ge=1, strict=True)
    edits: list[SegmentEdit] = Field(min_length=1, max_length=10000)


class ExportFormat(StrEnum):
    TXT = "txt"
    SRT = "srt"
    VTT = "vtt"
    JSON = "json"


class FailedFile(BaseModel):
    status: Literal["failed"] = "failed"
    code: str
    message: str


class TranscriptionBatch(BaseModel):
    options: TranscriptionOptions
    files: list[TranscribedFile | FailedFile]


class JobStatus(StrEnum):
    QUEUED = "queued"
    LOADING = "loading"
    DECODING = "decoding"
    TRANSCRIBING = "transcribing"
    CANCELLING = "cancelling"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class JobSummary(BaseModel):
    id: UUID
    batch_id: UUID
    filename: str
    options: TranscriptionOptions
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    finished_at: datetime | None = None
    status: JobStatus = JobStatus.QUEUED
    progress: int | None = 0
    processed_ms: int = 0
    error: FailedFile | None = None


class JobSnapshot(JobSummary):
    result: TranscribedFile | FailedFile | None = None


class JobBatch(BaseModel):
    batch_id: UUID
    jobs: list[JobSnapshot]


class HistoryBatch(BaseModel):
    id: UUID
    created_at: datetime
    jobs: list[JobSummary]


class JobHistory(BaseModel):
    batches: list[HistoryBatch]
    next_offset: int | None = None


class Health(BaseModel):
    status: str = "ok"


class ErrorResponse(BaseModel):
    code: str
    message: str
    request_id: str
