import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Request
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import ClientDisconnect

from app.config import Settings
from app.errors import AppError
from app.models.api import (
    LANGUAGE_CODES, ErrorResponse, FailedFile, ModelSize, TranscriptionBatch, TranscriptionOptions,
    UploadOptions, UploadValidation,
)
from app.services.media import DEMUXERS, validate_media


router = APIRouter(prefix="/api/uploads", tags=["uploads"])
OPTION_FIELDS = frozenset(TranscriptionOptions.model_fields)
UPLOAD_BODY = {"requestBody": {"required": True, "content": {"multipart/form-data": {"schema": {
    "type": "object", "required": ["files"], "properties": {
        "files": {"type": "array", "items": {"type": "string", "format": "binary"}},
        "model": {"type": "string", "enum": list(ModelSize), "default": "base"},
        "task": {"type": "string", "enum": ["transcribe", "translate"], "default": "transcribe"},
        "language": {"type": "string", "default": "auto"},
    },
}}}}}
ERROR_RESPONSES = {status: {"model": ErrorResponse} for status in (400, 403, 413, 415, 422, 500)}
JOB_SUBMISSION_ERRORS = {**ERROR_RESPONSES, **{status: {"model": ErrorResponse} for status in (409, 503, 507)}}


@router.get("/options", response_model=UploadOptions)
async def get_upload_options(request: Request) -> UploadOptions:
    settings = request.app.state.settings
    return UploadOptions(
        extensions=list(DEMUXERS), languages=sorted(LANGUAGE_CODES), models=list(ModelSize),
        installed_models=request.app.state.jobs.transcription.installed_models(),
        max_file_bytes=settings.max_file_bytes, max_request_bytes=settings.max_request_bytes,
        max_batch_files=settings.max_batch_files,
    )


class UploadParser(MultiPartParser):
    def __init__(self, request: Request, settings: Settings):
        super().__init__(
            request.headers, bounded_body(request, settings.max_request_bytes),
            max_files=settings.max_batch_files, max_fields=len(OPTION_FIELDS), max_part_size=1024,
        )
        self.max_file_bytes = settings.max_file_bytes
        self.file_bytes = 0
        self.complete = False

    def on_part_begin(self) -> None:
        super().on_part_begin()
        self.file_bytes = 0

    def on_part_data(self, data: bytes, start: int, end: int) -> None:
        if self._current_part.file is not None:
            self.file_bytes += end - start
            if self.file_bytes > self.max_file_bytes:
                raise AppError(413, "file_too_large", "A file exceeds the upload size limit")
        super().on_part_data(data, start, end)

    def on_end(self) -> None:
        self.complete = True


def check_request_size(request: Request, limit: int, message: str) -> None:
    lengths = request.headers.getlist("content-length")
    if not lengths:
        return
    try:
        if len(lengths) != 1 or not (lengths[0].isascii() and lengths[0].isdecimal()):
            raise ValueError
        length = int(lengths[0])
    except ValueError:
        raise AppError(400, "invalid_content_length", "The request has an invalid Content-Length") from None
    if length > limit:
        raise AppError(413, "request_too_large", message)


async def bounded_body(
    request: Request, limit: int, message: str = "The batch exceeds the request size limit",
) -> AsyncIterator[bytes]:
    received = 0
    async for chunk in request.stream():
        received += len(chunk)
        if received > limit:
            raise AppError(413, "request_too_large", message)
        yield chunk


@asynccontextmanager
async def parse_upload(request: Request) -> AsyncIterator[tuple[TranscriptionOptions, list[UploadFile]]]:
    settings = request.app.state.settings
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type != "multipart/form-data":
        raise AppError(415, "invalid_content_type", "Send files as multipart form data")
    check_request_size(request, settings.max_request_bytes, "The batch exceeds the request size limit")

    parser = UploadParser(request, settings)
    try:
        form = await parser.parse()
    except MultiPartException:
        raise AppError(400, "invalid_multipart", "Malformed form data or too many form parts") from None
    except ClientDisconnect:
        raise AppError(400, "upload_interrupted", "The upload was interrupted") from None

    try:
        if not parser.complete:
            raise AppError(400, "invalid_multipart", "The multipart upload is incomplete")
        uploads: list[UploadFile] = []
        fields: dict[str, str] = {}
        for key, value in form.multi_items():
            if key == "files" and isinstance(value, UploadFile):
                uploads.append(value)
            elif key in OPTION_FIELDS and isinstance(value, str) and key not in fields:
                fields[key] = value
            else:
                raise AppError(422, "invalid_form_field", "Use files and one value per transcription option")
        if not uploads:
            raise AppError(422, "missing_files", "Select at least one media file")
        try:
            options = TranscriptionOptions.model_validate(fields)
        except ValidationError:
            raise AppError(422, "invalid_options", "Check the model, task, and source language") from None

        yield options, uploads
    finally:
        await form.close()


@router.post("/validate", response_model=UploadValidation, responses=ERROR_RESPONSES, openapi_extra=UPLOAD_BODY)
async def validate_upload(request: Request) -> UploadValidation:
    async with parse_upload(request) as (options, uploads):
        files = [await run_in_threadpool(validate_media, file.file, file.filename, file.size or 0) for file in uploads]
        return UploadValidation(options=options, files=files)


@router.post(
    "/transcribe", response_model=TranscriptionBatch, deprecated=True,
    responses=JOB_SUBMISSION_ERRORS, openapi_extra=UPLOAD_BODY,
)
async def transcribe_upload(request: Request) -> TranscriptionBatch:
    async with parse_upload(request) as (options, uploads):
        jobs = await request.app.state.jobs.submit(options, uploads)
    await asyncio.gather(*(job.done.wait() for job in jobs))
    return TranscriptionBatch(options=options, files=[
        job.snapshot.result or FailedFile(code="cancelled", message="The transcription was cancelled")
        for job in jobs
    ])
