from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from fastapi.routing import APIRoute
from starlette.requests import ClientDisconnect

from app.config import MIB
from app.errors import AppError
from app.models.api import ErrorResponse, ExportFormat, JobBatch, JobHistory, JobSnapshot, TranscribedFile, TranscriptEdits
from app.routes.uploads import JOB_SUBMISSION_ERRORS, UPLOAD_BODY, bounded_body, check_request_size, parse_upload
from app.services.transcripts import MEDIA_TYPES, attachment_name, completed_transcript, export_content


class JobsRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()
        if "PATCH" not in self.methods:
            return handler

        async def limited_edit(request: Request) -> Response:
            limit = 4 * MIB
            message = "The edit exceeds the request size limit. Save fewer segments at a time."
            check_request_size(request, limit, message)
            body = bytearray()
            try:
                async for chunk in bounded_body(request, limit, message):
                    body.extend(chunk)
            except ClientDisconnect:
                raise AppError(400, "edit_interrupted", "The edit request was interrupted") from None

            async def receive():
                return {"type": "http.request", "body": bytes(body), "more_body": False}

            return await handler(Request(request.scope, receive))

        return limited_edit


router = APIRouter(prefix="/api/jobs", tags=["jobs"], route_class=JobsRoute)
NOT_FOUND = {404: {"model": ErrorResponse}}
TRANSCRIPT_ERRORS = {**NOT_FOUND, 409: {"model": ErrorResponse}, 422: {"model": ErrorResponse}}


@router.post("", status_code=202, response_model=JobBatch, responses=JOB_SUBMISSION_ERRORS, openapi_extra=UPLOAD_BODY)
async def submit_jobs(request: Request) -> JobBatch:
    async with parse_upload(request) as (options, uploads):
        jobs = await request.app.state.jobs.submit(options, uploads)
    return JobBatch(batch_id=jobs[0].snapshot.batch_id, jobs=[job.snapshot for job in jobs])


@router.get("", response_model=JobHistory)
async def get_history(
    request: Request, response: Response, limit: Annotated[int, Query(ge=1, le=50)] = 10,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> JobHistory:
    response.headers["Cache-Control"] = "no-store"
    return request.app.state.jobs.history(limit, offset)


@router.get("/{job_id}", response_model=JobSnapshot, responses=NOT_FOUND)
async def get_job(job_id: UUID, request: Request, response: Response) -> JobSnapshot:
    response.headers["Cache-Control"] = "no-store"
    return request.app.state.jobs.get(job_id)


@router.post("/{job_id}/cancel", response_model=JobSnapshot, responses=NOT_FOUND)
async def cancel_job(job_id: UUID, request: Request) -> JobSnapshot:
    return request.app.state.jobs.cancel(job_id)


@router.get("/{job_id}/transcript", response_model=TranscribedFile, responses=TRANSCRIPT_ERRORS)
async def get_transcript(job_id: UUID, request: Request, response: Response) -> TranscribedFile:
    response.headers["Cache-Control"] = "no-store"
    return completed_transcript(request.app.state.jobs.get(job_id))


@router.patch(
    "/{job_id}/transcript", response_model=TranscribedFile,
    responses={**TRANSCRIPT_ERRORS, 413: {"model": ErrorResponse}},
)
async def edit_transcript(job_id: UUID, edits: TranscriptEdits, request: Request, response: Response) -> TranscribedFile:
    response.headers["Cache-Control"] = "no-store"
    return request.app.state.jobs.store.edit(job_id, edits)


@router.get("/{job_id}/export/{format}", response_class=Response, responses=TRANSCRIPT_ERRORS)
async def export_transcript(job_id: UUID, format: ExportFormat, request: Request) -> Response:
    job = request.app.state.jobs.get(job_id)
    return Response(
        content=export_content(job, format), media_type=MEDIA_TYPES[format], headers={
            "Content-Disposition": attachment_name(job.filename, format),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
