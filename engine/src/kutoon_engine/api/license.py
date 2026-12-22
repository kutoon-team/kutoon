"""Licence: its state, importing a file, activating with a code, refreshing and releasing."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from starlette.concurrency import run_in_threadpool

from kutoon_engine.license import LicenseError, LicenseStore
from kutoon_engine.schemas import ErrorCode, LicenseActivateRequest, LicenseImportRequest, LicenseState


def license_router(store: LicenseStore, api_error) -> APIRouter:
    router = APIRouter()

    async def guarded(call, *args) -> LicenseState:
        try:
            return await run_in_threadpool(call, *args)
        except LicenseError as exc:
            raise api_error(422, ErrorCode.INVALID_REQUEST, str(exc)) from None

    @router.get("/license", response_model=LicenseState, response_model_by_alias=True)
    async def state() -> LicenseState:
        return await run_in_threadpool(store.state)

    @router.post("/license/import", response_model=LicenseState, response_model_by_alias=True)
    async def import_(body: LicenseImportRequest) -> LicenseState:
        if body.path:
            try:
                text = Path(body.path).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                raise api_error(422, ErrorCode.INVALID_REQUEST, "读不了这个授权文件") from None
        elif body.text:
            text = body.text
        else:
            raise api_error(422, ErrorCode.INVALID_REQUEST, "没有授权内容")
        return await guarded(store.install, text)

    @router.post("/license/activate", response_model=LicenseState, response_model_by_alias=True)
    async def activate(body: LicenseActivateRequest) -> LicenseState:
        return await guarded(store.activate, body.code)

    @router.post("/license/refresh", response_model=LicenseState, response_model_by_alias=True)
    async def refresh() -> LicenseState:
        return await guarded(store.refresh)

    @router.post("/license/deactivate", response_model=LicenseState, response_model_by_alias=True)
    async def deactivate() -> LicenseState:
        return await guarded(store.deactivate)

    @router.post("/license/remove", response_model=LicenseState, response_model_by_alias=True)
    async def remove() -> LicenseState:
        return await run_in_threadpool(store.remove)

    return router
