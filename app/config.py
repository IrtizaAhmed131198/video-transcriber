from pathlib import Path
import os

from pydantic import BaseModel, Field, model_validator


PROJECT_ROOT = Path(__file__).resolve().parent.parent
MIB = 1024**2
LOOPBACK_HOST = "127.0.0.1"


class Settings(BaseModel):
    port: int = Field(default=8000, ge=1, le=65535)
    data_dir: Path = PROJECT_ROOT / "data"
    models_dir: Path = PROJECT_ROOT / "models"
    max_file_bytes: int = Field(default=128 * MIB, gt=0)
    max_request_bytes: int = Field(default=256 * MIB, gt=0)
    max_batch_files: int = Field(default=8, ge=1, le=32)
    cpu_threads: int = Field(default_factory=lambda: min(2, os.cpu_count() or 1), ge=1, le=64)
    audio_chunk_seconds: int = Field(default=120, ge=5, le=300)
    max_audio_seconds: int = Field(default=4 * 60 * 60, gt=0)
    max_pending_jobs: int = Field(default=16, ge=1, le=128)
    cancel_grace_seconds: float = Field(default=2, gt=0, le=10)

    @model_validator(mode="after")
    def validate_upload_limits(self) -> "Settings":
        if self.max_request_bytes <= self.max_file_bytes:
            raise ValueError("The request limit must exceed the file limit for multipart overhead")
        return self

    @classmethod
    def from_environment(cls) -> "Settings":
        overrides = {
            field: os.environ[f"TRANSCRIBER_{field.upper()}"]
            for field in cls.model_fields
            if f"TRANSCRIBER_{field.upper()}" in os.environ
        }
        return cls.model_validate(overrides)
