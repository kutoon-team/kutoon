"""Model management: what is installed, and installing or removing the optional components."""

from __future__ import annotations

import logging

from fastapi import APIRouter
from starlette.concurrency import run_in_threadpool

from kutoon_engine.assets.store import AssetError, ModelStore
from kutoon_engine.runtime import hardware
from kutoon_engine.runtime.jobs import JobBusy, JobContext, JobFailure, JobManager
from kutoon_engine.schemas import ComponentInfo, ErrorCode, GpuInfo, HardwareState, JobStatus, ModelRequest, ModelsState

log = logging.getLogger(__name__)
#: Install jobs run one at a time: they share the network and the disk.
JOB_PATH = "models"


def models_state(store: ModelStore) -> ModelsState:
    return ModelsState(
        models=[
            ComponentInfo(
                id=spec.name,
                title=spec.title or spec.name,
                description=spec.description,
                license=spec.license,
                size=spec.size,
                installed=store.is_installed(spec.name),
                optional=spec.optional,
                supported=spec.supported,
            )
            for spec in store.specs.values()
        ]
    )


def model_router(store: ModelStore, jobs: JobManager, api_error) -> APIRouter:
    router = APIRouter()

    def known(model: str):
        try:
            spec = store.spec(model)
        except AssetError:
            raise api_error(404, ErrorCode.NOT_FOUND, f"未知的组件：{model}") from None
        if not spec.supported:
            raise api_error(409, ErrorCode.UNSUPPORTED, f"「{spec.title}」不支持这台电脑的系统")
        return spec

    @router.get("/system/hardware", response_model=HardwareState, response_model_by_alias=True)
    async def system_hardware() -> HardwareState:
        hw = await run_in_threadpool(hardware.detect)
        rec = hardware.recommend(hw)
        gpu = None if hw.gpu is None else GpuInfo(name=hw.gpu.name, memory_gb=hw.gpu.memory_gb, kind=hw.gpu.kind)
        return HardwareState(
            os=hw.os,
            arch=hw.arch,
            cpu=hw.cpu,
            memory_gb=hw.memory_gb,
            gpu=gpu,
            tier=rec.tier,
            reasons=list(rec.reasons),
            local_draft=rec.local_draft,
            local_redraw=rec.local_redraw,
            draft_model=rec.draft_model,
        )

    @router.get("/models", response_model=ModelsState, response_model_by_alias=True)
    async def list_models() -> ModelsState:
        return await run_in_threadpool(models_state, store)

    @router.post("/models/install", response_model=JobStatus, response_model_by_alias=True, status_code=202)
    async def install(body: ModelRequest) -> JobStatus:
        spec = known(body.id)

        def run(ctx: JobContext) -> None:
            total = spec.size
            done_before = [0]

            def progress(done: int, _total: int) -> None:
                ctx.progress("download", min(total, done_before[0] + done), total)

            for file in spec.files:  # per file: the store reports bytes of the current file
                store.fetch_file(spec.name, file, progress)
                done_before[0] += file.size
            ctx.progress("download", total, total)
            if spec.runtime == "llama.cpp" and store.runtime_path(spec.runtime) is None:
                from kutoon_engine.runtime import llama

                try:
                    llama.ensure(store.llama_dir, progress=lambda done, size: ctx.progress("runtime", done, size))
                except llama.LlamaError as exc:
                    raise JobFailure(ErrorCode.INTERNAL, str(exc)) from exc
            log.info("installed %s", spec.name)

        try:
            return jobs.submit("install", JOB_PATH, run)
        except JobBusy as exc:
            raise api_error(409, ErrorCode.BUSY, f"job {exc} is already running") from None

    @router.post("/models/remove", response_model=ModelsState, response_model_by_alias=True)
    async def remove(body: ModelRequest) -> ModelsState:
        spec = known(body.id)
        if not spec.optional:
            raise api_error(409, ErrorCode.INVALID_REQUEST, f"「{spec.title}」是必需组件，不能删除")
        await run_in_threadpool(store.remove, spec.name)
        return await run_in_threadpool(models_state, store)

    return router
