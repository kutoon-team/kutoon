"""Licence: its state (with this computer's machine code), entering an activation code, removing it."""

from __future__ import annotations

from fastapi import APIRouter
from starlette.concurrency import run_in_threadpool

from kutoon_engine.license import LicenseError, LicenseStore
from kutoon_engine.schemas import ErrorCode, LicenseInstallRequest, LicenseState


def license_router(store: LicenseStore, api_error) -> APIRouter:
    router = APIRouter()

    @router.get("/license", response_model=LicenseState, response_model_by_alias=True)
    async def state() -> LicenseState:
        return await run_in_threadpool(store.state)

    @router.post("/license/install", response_model=LicenseState, response_model_by_alias=True)
    async def install(body: LicenseInstallRequest) -> LicenseState:
        try:
            return await run_in_threadpool(store.install, body.code)
        except LicenseError as exc:
            raise api_error(422, ErrorCode.INVALID_REQUEST, str(exc)) from None

    @router.post("/license/remove", response_model=LicenseState, response_model_by_alias=True)
    async def remove() -> LicenseState:
        return await run_in_threadpool(store.remove)

    return router
