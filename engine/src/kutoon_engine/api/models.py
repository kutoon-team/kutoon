"""Model management: what is prepared, importing or linking what the user downloaded, removing it.

The app does not download models (user decision 2026-12-18): it names each download page and file,
and checks the sha256 of what the user picked. `/models/install` (download) stays only for the
SwiftUI app until it is retired (M5 P4).
"""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi import APIRouter
from starlette.concurrency import run_in_threadpool

from kutoon_engine.assets.store import RUNTIME_ID, AssetError, ModelStore, file_index
from kutoon_engine.runtime import hardware
from kutoon_engine.runtime.jobs import JobBusy, JobContext, JobFailure, JobManager
from kutoon_engine.schemas import (
    ComponentFile,
    ComponentInfo,
    ErrorCode,
    GpuInfo,
    HardwareState,
    JobStatus,
    ModelAttachRequest,
    ModelRequest,
    ModelScanRequest,
    ModelsState,
)

log = logging.getLogger(__name__)
#: Install jobs run one at a time: they share the network and the disk.
JOB_PATH = "models"


def runtime_info(store: ModelStore) -> ComponentInfo:
    from kutoon_engine.runtime import llama

    which = llama.backend()
    state = store.runtime_state()
    exe = store.runtime_path("llama.cpp")
    base = f"https://github.com/ggml-org/llama.cpp/releases/download/{llama.LLAMA_BUILD}"
    return ComponentInfo(
        id=RUNTIME_ID,
        title=f"运行库 llama.cpp {llama.LLAMA_BUILD}",
        description="本地初译、拟声词识别等 GGUF 模型在它里面运行",
        license="MIT",
        size=0,
        installed=state == "ready",
        optional=False,
        supported=True,
        state=state,
        linked=bool(store.links().get(RUNTIME_ID)),
        source=llama.release_page(),
        files=[ComponentFile(name=name, size=0, url=f"{base}/{name}") for name, _ in llama.LLAMA_ASSETS[which]],
        location=str(exe.parent) if exe else None,
    )


def models_state(store: ModelStore) -> ModelsState:
    models = []
    for spec in store.specs.values():
        state = store.state(spec.name) if spec.supported else "none"
        location = store.location(spec.name)
        models.append(
            ComponentInfo(
                id=spec.name,
                title=spec.title or spec.name,
                description=spec.description,
                license=spec.license,
                size=spec.size,
                installed=state == "ready" and store.is_installed(spec.name),
                optional=spec.optional,
                supported=spec.supported,
                state=state,
                linked=store.is_linked(spec.name),
                source=spec.source,
                files=[
                    ComponentFile(name=f.name if "/" in f.name else f.upstream_name, size=f.size, url=f.urls[0])
                    for f in spec.files
                ],
                location=str(location) if location else None,
                needs_runtime=spec.runtime == "llama.cpp",
            )
        )
    needs_runtime = any(s.runtime == "llama.cpp" and s.supported for s in store.specs.values())
    return ModelsState(models=models, runtime=runtime_info(store) if needs_runtime else None, folder=str(store.root))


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

    def submit(run) -> JobStatus:
        try:
            return jobs.submit("attach", JOB_PATH, run)
        except JobBusy as exc:
            raise api_error(409, ErrorCode.BUSY, f"job {exc} is already running") from None

    @router.post("/models/attach", response_model=JobStatus, response_model_by_alias=True, status_code=202)
    async def attach(body: ModelAttachRequest) -> JobStatus:
        """Imports or links what the user downloaded for one component, after checking its sha256."""
        paths = [Path(p).expanduser() for p in body.paths]
        if not any(p.exists() for p in paths):
            raise api_error(404, ErrorCode.NOT_FOUND, "选的文件不存在")
        if body.id != RUNTIME_ID:
            known(body.id)

        def run(ctx: JobContext) -> None:
            def progress(done: int, total: int) -> None:
                ctx.progress("verify", done, total)

            try:
                if body.id == RUNTIME_ID:
                    store.attach_runtime(paths, body.mode, progress)
                else:
                    store.attach(body.id, paths, body.mode, progress)
            except AssetError as exc:
                raise JobFailure(ErrorCode.INVALID_REQUEST, str(exc)) from exc
            log.info("%s %s", "linked" if body.mode == "link" else "imported", body.id)

        return submit(run)

    @router.post("/models/scan", response_model=JobStatus, response_model_by_alias=True, status_code=202)
    async def scan(body: ModelScanRequest) -> JobStatus:
        """Looks through a folder for every component not ready yet; imports or links those found."""
        folder = Path(body.folder).expanduser()
        if not folder.is_dir():
            raise api_error(404, ErrorCode.NOT_FOUND, "文件夹不存在")

        def run(ctx: JobContext) -> None:
            ctx.progress("scan", 0, 0)
            index = file_index([folder])
            todo = [
                s
                for s in store.specs.values()
                if s.supported
                and store.state(s.name) != "ready"
                and all(any(n in index for n in f.names) for f in s.files)
            ]
            for i, spec in enumerate(todo):
                ctx.progress("verify", i, len(todo))
                try:
                    store.attach(spec.name, [folder], body.mode, index=index)
                except AssetError as exc:
                    log.info("scan: %s not attached: %s", spec.name, exc)
            if store.runtime_state() != "ready":
                try:
                    store.attach_runtime([folder], body.mode)
                except AssetError as exc:
                    log.info("scan: llama.cpp not attached: %s", exc)
            ctx.progress("verify", len(todo), len(todo))

        return submit(run)

    @router.post("/models/remove", response_model=ModelsState, response_model_by_alias=True)
    async def remove(body: ModelRequest) -> ModelsState:
        """Unlinks a linked component (its files stay), or deletes an imported one."""
        if body.id == RUNTIME_ID:
            await run_in_threadpool(store.remove_runtime)
        else:
            await run_in_threadpool(store.remove, known(body.id).name)
        return await run_in_threadpool(models_state, store)

    return router
