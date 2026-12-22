"""FastAPI application factory."""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field

import psutil
from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from kutoon_engine import API_VERSION, __version__
from kutoon_engine.api.chapters import ApiError, chapter_router
from kutoon_engine.api.fonts import font_router
from kutoon_engine.api.license import license_router
from kutoon_engine.api.models import model_router
from kutoon_engine.api.security import TokenAuthMiddleware
from kutoon_engine.glossary.edits import GlossaryEditError
from kutoon_engine.review import EditError
from kutoon_engine.review.service import ChapterService
from kutoon_engine.review.store import RevisionConflict
from kutoon_engine.runtime.models import ModelRegistry
from kutoon_engine.schemas import (
    EngineStatus,
    ErrorBody,
    ErrorCode,
    ErrorResponse,
    HealthResponse,
    MemoryInfo,
    StripLayout,
    StripLayoutRequest,
)
from kutoon_engine.sfx.dictionary import SfxConflict, SfxEditError
from kutoon_engine.strip import StripError, build_layout

log = logging.getLogger(__name__)


@dataclass
class EngineState:
    models: ModelRegistry = field(default_factory=ModelRegistry)
    started_at: float = field(default_factory=time.monotonic)
    process: psutil.Process = field(default_factory=psutil.Process)
    chapters: ChapterService | None = None

    def __post_init__(self) -> None:
        if self.chapters is None:
            self.chapters = ChapterService(self.models)


def _error(status: int, code: ErrorCode, message: str, *, retryable: bool = False) -> JSONResponse:
    body = ErrorResponse(error=ErrorBody(code=code, message=message, retryable=retryable))
    return JSONResponse(status_code=status, content=body.model_dump(by_alias=True, mode="json"))


def create_app(token: str, state: EngineState | None = None) -> FastAPI:
    state = state or EngineState()
    # No models in M0: startup is complete as soon as the app object exists.
    state.models.mark_startup_complete()

    app = FastAPI(title="Kutoon Engine", version=__version__, docs_url=None, redoc_url=None)
    app.state.engine = state
    app.add_middleware(TokenAuthMiddleware, token=token)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = ErrorCode.NOT_FOUND if exc.status_code == 404 else ErrorCode.INTERNAL
        return _error(exc.status_code, code, str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def _invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        fields = ", ".join(".".join(str(p) for p in err["loc"]) for err in exc.errors())
        return _error(422, ErrorCode.INVALID_REQUEST, f"invalid request: {fields}")

    @app.exception_handler(StripError)
    async def _strip_error(_: Request, exc: StripError) -> JSONResponse:
        status = {"notFound": 404, "noImages": 422}.get(exc.code, 400)
        return _error(status, ErrorCode(exc.code), exc.message)

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        return _error(exc.status, exc.code, exc.message)

    @app.exception_handler(EditError)
    async def _edit_error(_: Request, exc: EditError) -> JSONResponse:
        return _error(400, ErrorCode.INVALID_REQUEST, str(exc))

    @app.exception_handler(GlossaryEditError)
    async def _glossary_edit_error(_: Request, exc: GlossaryEditError) -> JSONResponse:
        return _error(400, ErrorCode.INVALID_REQUEST, str(exc))

    @app.exception_handler(SfxEditError)
    async def _sfx_edit_error(_: Request, exc: SfxEditError) -> JSONResponse:
        return _error(400, ErrorCode.INVALID_REQUEST, str(exc))

    @app.exception_handler(SfxConflict)
    async def _sfx_conflict(_: Request, exc: SfxConflict) -> JSONResponse:
        return _error(409, ErrorCode.CONFLICT, f"SFX dictionary changed (revision {exc.current.revision}); reload")

    @app.exception_handler(RevisionConflict)
    async def _conflict(_: Request, exc: RevisionConflict) -> JSONResponse:
        return _error(409, ErrorCode.CONFLICT, f"regions changed (revision {exc.current.revision}); reload")

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        # Log the type only: exception messages may carry OCR or translated text.
        log.exception("unhandled error: %s", type(exc).__name__)
        return _error(500, ErrorCode.INTERNAL, "Internal engine error", retryable=True)

    @app.get("/health", response_model=HealthResponse, response_model_by_alias=True)
    def health() -> HealthResponse:
        vm = psutil.virtual_memory()
        return HealthResponse(
            status=EngineStatus.READY if state.models.ready else EngineStatus.STARTING,
            version=__version__,
            api_version=API_VERSION,
            pid=os.getpid(),
            uptime_seconds=round(time.monotonic() - state.started_at, 3),
            models=state.models.snapshot(),
            memory=MemoryInfo(
                rss_bytes=state.process.memory_info().rss,
                system_total_bytes=vm.total,
                system_available_bytes=vm.available,
            ),
        )

    @app.post("/strips/layout", response_model=StripLayout, response_model_by_alias=True)
    async def strip_layout(body: StripLayoutRequest) -> StripLayout:
        """Place a chapter's slices on a virtual strip (reads image headers only)."""
        return await run_in_threadpool(build_layout, body.path)

    assert state.chapters is not None
    app.include_router(chapter_router(state.chapters))
    app.include_router(model_router(state.chapters.assets, state.chapters.jobs, ApiError))
    app.include_router(font_router(ApiError))
    app.include_router(license_router(state.chapters.licenses, ApiError))
    return app
