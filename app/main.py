from contextlib import asynccontextmanager
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import re
from uuid import uuid4

from fastapi import FastAPI, Request
import uvicorn
from starlette.responses import FileResponse
from starlette.staticfiles import StaticFiles

from app.config import LOOPBACK_HOST, Settings
from app.errors import AppError, error_response, install_error_handlers
from app.routes import health, jobs, uploads
from app.services.jobs import JobManager


LOCAL_HOST = re.compile(r"(?:localhost|127\.0\.0\.1)(?::[0-9]{1,5})?", re.IGNORECASE)
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_environment()
    logger = logging.Logger("video_transcriber", logging.INFO)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        log_dir = settings.data_dir / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            log_dir / "app.log", maxBytes=1024**2, backupCount=3, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
        logger.info("Backend started")
        try:
            manager = JobManager(settings, logger)
            await manager.start()
            app.state.jobs = manager
            try:
                yield
            finally:
                await manager.stop()
        finally:
            logger.info("Backend stopped")
            logger.removeHandler(handler)
            handler.close()

    app = FastAPI(title="Video Transcriber", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.settings = settings
    app.state.logger = logger
    install_error_handlers(app)

    @app.middleware("http")
    async def validate_local_request(request: Request, call_next):
        request.state.request_id = uuid4().hex
        hosts = request.headers.getlist("host")
        if len(hosts) != 1 or LOCAL_HOST.fullmatch(hosts[0]) is None:
            return error_response(request, AppError(400, "invalid_host", "Use the local server address"))
        if request.method not in SAFE_METHODS or request.url.path.startswith("/api/"):
            origins = request.headers.getlist("origin")
            expected_origin = f"{request.url.scheme}://{hosts[0].lower()}"
            if (origins and [origin.lower() for origin in origins] != [expected_origin]) or (
                request.headers.get("sec-fetch-site") == "cross-site"
            ):
                return error_response(request, AppError(403, "invalid_origin", "Use the same local origin"))

        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        return response

    app.include_router(health.router)
    app.include_router(uploads.router)
    app.include_router(jobs.router)
    app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")

    @app.get("/", include_in_schema=False)
    async def workspace() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers={
            "Content-Security-Policy": "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
            "X-Content-Type-Options": "nosniff",
        })

    return app


app = create_app()


if __name__ == "__main__":
    uvicorn.run(
        app, host=LOOPBACK_HOST, port=app.state.settings.port,
        proxy_headers=False, access_log=False,
    )
