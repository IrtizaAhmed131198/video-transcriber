from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse

from app.models.api import ErrorResponse


class AppError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def error_response(
    request: Request, error: AppError, headers: dict[str, str] | None = None
) -> JSONResponse:
    request_id = request.state.request_id
    payload = ErrorResponse(code=error.code, message=error.message, request_id=request_id)
    if error.status < 500:
        request.app.state.logger.info(
            "Request %s rejected (%s %s)", request_id, error.status, error.code
        )
    return JSONResponse(
        status_code=error.status,
        content=payload.model_dump(),
        headers={**(headers or {}), "X-Request-ID": request_id, "Cross-Origin-Resource-Policy": "same-origin"},
    )


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, error: AppError) -> JSONResponse:
        return error_response(request, error)

    @app.exception_handler(RequestValidationError)
    async def handle_validation(request: Request, error: RequestValidationError) -> JSONResponse:
        return error_response(request, AppError(422, "invalid_request", "Invalid request parameters"))

    @app.exception_handler(HTTPException)
    async def handle_http(request: Request, error: HTTPException) -> JSONResponse:
        messages = {404: "Endpoint not found", 405: "Method not allowed"}
        failure = AppError(error.status_code, "http_error", messages.get(error.status_code, "Request failed"))
        return error_response(request, failure, error.headers)

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, error: Exception) -> JSONResponse:
        request.app.state.logger.error(
            "Unhandled error for request %s", request.state.request_id, exc_info=error
        )
        return error_response(request, AppError(500, "internal_error", "An internal error occurred"))
