"""Chapter review endpoints and background jobs (with SSE progress)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response, StreamingResponse

from kutoon_engine.language import convert
from kutoon_engine.review.service import ChapterService
from kutoon_engine.runtime.jobs import JobBusy, JobFailure
from kutoon_engine.schemas import (
    ChapterConvertRequest,
    ChapterJobRequest,
    ChapterRegions,
    ChapterRequest,
    ChapterReviewRequest,
    ChapterState,
    CleanPatchRequest,
    CleanRegionsRequest,
    ConvertRequest,
    ConvertResponse,
    DetectRequest,
    ErrorCode,
    ExportRequest,
    ExportStarted,
    Glossary,
    GlossaryEditRequest,
    GlossaryState,
    JobState,
    JobStatus,
    LetteringRequest,
    LetteringState,
    RegionEditRequest,
    RenderRequest,
    RulesEditRequest,
    SeriesRequest,
    SeriesRules,
    SeriesState,
    SfxDictionaryRequest,
    SfxDictionaryState,
    SfxEditRequest,
    TypesetDefaultsEditRequest,
    WorkSettingsEditRequest,
    WorkSettingsState,
)
from kutoon_engine.work import WorkSettingsError

#: Seconds between SSE keep-alive comments while a job is quiet.
_HEARTBEAT = 3.0  # well under the app's 10 s idle timeout (a 10 s heartbeat raced it, 2026-11-06)


class ApiError(Exception):
    def __init__(self, status: int, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def chapter_router(service: ChapterService) -> APIRouter:
    router = APIRouter()

    @router.post("/chapters/state", response_model=ChapterState, response_model_by_alias=True)
    async def chapter_state(body: ChapterRequest) -> ChapterState:
        """Layout plus saved regions (empty before the first detection)."""
        return await run_in_threadpool(service.state, body.path)

    @router.post("/chapters/regions/edit", response_model=ChapterRegions, response_model_by_alias=True)
    async def edit_regions(body: RegionEditRequest) -> ChapterRegions:
        """Apply create/update/delete ops atomically; 409 `conflict` when `baseRevision` is stale."""
        return await run_in_threadpool(service.edit, body.path, body.base_revision, body.ops)

    @router.post("/chapters/review", response_model=ChapterRegions, response_model_by_alias=True)
    async def review(body: ChapterReviewRequest) -> ChapterRegions:
        """Finish the review (all regions become human-approved) or reopen it."""
        return await run_in_threadpool(service.set_review, body.path, body.base_revision, body.complete)

    @router.post("/chapters/detect", response_model=JobStatus, response_model_by_alias=True, status_code=202)
    async def detect(body: DetectRequest) -> JobStatus:
        """Queue region detection; human-reviewed regions are preserved when it merges.
        `restoreDeleted` lets it bring back auto boxes the user deleted."""
        try:
            return await run_in_threadpool(service.start_detection, body.path, body.restore_deleted)
        except JobBusy as exc:
            raise ApiError(409, ErrorCode.BUSY, f"job {exc} is already running for this chapter") from None

    @router.post("/chapters/ocr", response_model=JobStatus, response_model_by_alias=True, status_code=202)
    async def ocr(body: ChapterJobRequest) -> JobStatus:
        """Queue source-text recognition (or of `regionIds` again); requires a finished chapter
        review (409 `reviewRequired`)."""
        try:
            return await run_in_threadpool(service.start_ocr, body.path, region_ids=body.region_ids)
        except JobBusy as exc:
            raise ApiError(409, ErrorCode.BUSY, f"job {exc} is already running for this chapter") from None
        except JobFailure as exc:
            raise ApiError(409, exc.code, exc.message) from None

    @router.post("/series/glossary", response_model=GlossaryState, response_model_by_alias=True)
    async def glossary(body: ChapterRequest) -> GlossaryState:
        """The glossary of the series this chapter belongs to."""
        return await run_in_threadpool(service.glossary_state, body.path)

    @router.post("/series/glossary/edit", response_model=Glossary, response_model_by_alias=True)
    async def edit_glossary(body: GlossaryEditRequest) -> Glossary:
        """Human upserts/deletes; edited entries become locked. 409 `conflict` on a stale revision."""
        return await run_in_threadpool(service.edit_glossary, body.path, body.base_revision, body.ops)

    @router.post("/chapters/clean/patch", response_model=JobStatus, response_model_by_alias=True, status_code=202)
    async def clean_patch(body: CleanPatchRequest) -> JobStatus:
        """Brush touch-up of the clean images (inpaint, restore the original, or paint a colour). Undoable."""
        try:
            return await run_in_threadpool(
                service.start_clean_patch, body.path, body.mode, body.strokes, body.color, body.translucent
            )
        except JobBusy as exc:
            raise ApiError(409, ErrorCode.BUSY, f"job {exc} is already running for this chapter") from None
        except JobFailure as exc:
            raise ApiError(409, exc.code, exc.message) from None

    @router.post("/chapters/clean/restore", response_model=JobStatus, response_model_by_alias=True, status_code=202)
    async def clean_restore(body: ChapterJobRequest) -> JobStatus:
        """Original put back in the selected regions' boxes except their letters. Undoable."""
        if not body.region_ids:
            raise ApiError(400, ErrorCode.INVALID_REQUEST, "regionIds is required")
        try:
            return await run_in_threadpool(service.start_clean_restore, body.path, body.region_ids)
        except JobBusy as exc:
            raise ApiError(409, ErrorCode.BUSY, f"job {exc} is already running for this chapter") from None
        except JobFailure as exc:
            raise ApiError(409, exc.code, exc.message) from None

    @router.post("/chapters/sfx/spots", response_model=JobStatus, response_model_by_alias=True, status_code=202)
    async def sfx_spots(body: ChapterJobRequest) -> JobStatus:
        """按原图位置重复: each place an SFX is drawn becomes its own SFX region (same translation)."""
        try:
            return await run_in_threadpool(service.start_sfx_spots, body.path, body.region_ids or [])
        except JobBusy as exc:
            raise ApiError(409, ErrorCode.BUSY, f"job {exc} is already running for this chapter") from None
        except JobFailure as exc:
            raise ApiError(409, exc.code, exc.message) from None

    @router.post("/chapters/sfx/look", response_model=JobStatus, response_model_by_alias=True, status_code=202)
    async def sfx_look(body: ChapterJobRequest) -> JobStatus:
        """Ask Gemini how the translated SFX are drawn (arrangement, art style) where unknown."""
        try:
            return await run_in_threadpool(service.start_sfx_look, body.path, body.region_ids)
        except JobBusy as exc:
            raise ApiError(409, ErrorCode.BUSY, f"job {exc} is already running for this chapter") from None
        except JobFailure as exc:
            raise ApiError(409, exc.code, exc.message) from None

    @router.post("/chapters/clean/regions", response_model=JobStatus, response_model_by_alias=True, status_code=202)
    async def clean_regions(body: CleanRegionsRequest) -> JobStatus:
        """Choose how the given regions are erased (auto / nano_banana) and erase them again now. Undoable."""
        try:
            return await run_in_threadpool(service.start_clean_regions, body.path, body.region_ids, body.method)
        except JobBusy as exc:
            raise ApiError(409, ErrorCode.BUSY, f"job {exc} is already running for this chapter") from None
        except JobFailure as exc:
            raise ApiError(409, exc.code, exc.message) from None

    @router.post("/chapters/clean/undo", response_model=ChapterRegions, response_model_by_alias=True)
    async def clean_undo(body: ChapterRequest) -> ChapterRegions:
        """Undo the newest brush touch-up."""
        try:
            return await run_in_threadpool(service.undo_clean_patch, body.path)
        except JobFailure as exc:
            raise ApiError(409, exc.code, exc.message) from None

    @router.post("/series/chapters", response_model=SeriesState, response_model_by_alias=True)
    async def series_chapters(body: SeriesRequest) -> SeriesState:
        """Every chapter of a work with its progress (the library)."""
        from kutoon_engine.series import series_state

        try:
            return await run_in_threadpool(series_state, body.path)
        except OSError as exc:
            raise ApiError(404, ErrorCode.NOT_FOUND, f"无法读取作品文件夹：{exc}") from None

    @router.post("/series/settings", response_model=WorkSettingsState, response_model_by_alias=True)
    async def work_settings(body: ChapterRequest) -> WorkSettingsState:
        """Languages of the work this chapter belongs to (defaults when nothing is saved yet)."""
        return await run_in_threadpool(service.work_state, body.path)

    @router.post("/series/settings/edit", response_model=WorkSettingsState, response_model_by_alias=True)
    async def edit_work_settings(body: WorkSettingsEditRequest) -> WorkSettingsState:
        """Set the work's languages. 400 for a combination not supported yet, 409 on a stale revision."""
        try:
            return await run_in_threadpool(
                service.save_work,
                body.path,
                body.base_revision,
                body.source_language,
                body.target_language,
                body.workflow,
            )
        except WorkSettingsError as exc:
            raise ApiError(400, ErrorCode.INVALID_REQUEST, str(exc)) from None

    @router.post("/chapters/convert", response_model=ChapterRegions, response_model_by_alias=True)
    async def convert_chapter(body: ChapterConvertRequest) -> ChapterRegions:
        """Convert this chapter's translations to another Chinese script, keeping their flags."""
        return await run_in_threadpool(service.convert_chapter, body.path, body.target_language)

    @router.post("/series/typeset-defaults/edit", response_model=WorkSettingsState, response_model_by_alias=True)
    async def edit_typeset_defaults(body: TypesetDefaultsEditRequest) -> WorkSettingsState:
        """Work-wide lettering defaults (dialogue / SFX / captions). 409 on a stale revision."""
        return await run_in_threadpool(
            service.save_typeset_defaults, body.path, body.base_revision, body.typeset_defaults
        )

    @router.post("/text/convert", response_model=ConvertResponse, response_model_by_alias=True)
    async def convert_text(body: ConvertRequest) -> ConvertResponse:
        """Simplified Chinese -> the target variant (for text the app puts on the page itself)."""
        return ConvertResponse(texts=[convert(t, body.target_language) or "" for t in body.texts])

    @router.post("/series/rules", response_model=SeriesRules, response_model_by_alias=True)
    async def series_rules(body: ChapterRequest) -> SeriesRules:
        """Replacement rules of the work this chapter belongs to."""
        return await run_in_threadpool(service.rules_state, body.path)

    @router.post("/series/rules/edit", response_model=SeriesRules, response_model_by_alias=True)
    async def edit_series_rules(body: RulesEditRequest) -> SeriesRules:
        """Replace the whole rule list. 409 `conflict` on a stale revision."""
        return await run_in_threadpool(service.save_rules, body.path, body.base_revision, body.rules)

    @router.post("/sfx/dictionary", response_model=SfxDictionaryState, response_model_by_alias=True)
    async def sfx_dictionary(body: SfxDictionaryRequest) -> SfxDictionaryState:
        """The SFX dictionary of a language (built-in + the user's entries), shared by every work."""
        return await run_in_threadpool(service.sfx.state, body.language)

    @router.post("/sfx/dictionary/edit", response_model=SfxDictionaryState, response_model_by_alias=True)
    async def edit_sfx_dictionary(body: SfxEditRequest) -> SfxDictionaryState:
        """Upsert/delete the user's entries. 409 `conflict` on a stale revision."""
        return await run_in_threadpool(service.sfx.edit, body.language, body.base_revision, body.ops)

    @router.post("/chapters/glossary", response_model=JobStatus, response_model_by_alias=True, status_code=202)
    async def extract_glossary(body: ChapterRequest) -> JobStatus:
        """Queue DeepSeek extraction of names/terms/addresses for this chapter."""
        try:
            return await run_in_threadpool(service.start_glossary, body.path)
        except JobBusy as exc:
            raise ApiError(409, ErrorCode.BUSY, f"job {exc} is already running for this chapter") from None
        except JobFailure as exc:
            raise ApiError(409, exc.code, exc.message) from None

    @router.post("/chapters/draft", response_model=JobStatus, response_model_by_alias=True, status_code=202)
    async def draft(body: ChapterJobRequest) -> JobStatus:
        """Queue local Hy-MT2 drafts (omlx). Needs review, OCR and the glossary/minors check first."""
        try:
            return await run_in_threadpool(service.start_draft, body.path, region_ids=body.region_ids)
        except JobBusy as exc:
            raise ApiError(409, ErrorCode.BUSY, f"job {exc} is already running for this chapter") from None
        except JobFailure as exc:
            raise ApiError(409, exc.code, exc.message) from None

    @router.post("/chapters/polish", response_model=JobStatus, response_model_by_alias=True, status_code=202)
    async def polish(body: ChapterJobRequest) -> JobStatus:
        """Queue DeepSeek polish (dialogue + inferred SFX). Same safety gate as the draft."""
        try:
            return await run_in_threadpool(service.start_polish, body.path, region_ids=body.region_ids)
        except JobBusy as exc:
            raise ApiError(409, ErrorCode.BUSY, f"job {exc} is already running for this chapter") from None
        except JobFailure as exc:
            raise ApiError(409, exc.code, exc.message) from None

    @router.get("/chapters/image")
    async def image(path: str, index: int, kind: Literal["original", "clean"] = "original") -> FileResponse:
        """One slice's original or clean image (only files of this chapter's layout)."""
        try:
            file = await run_in_threadpool(service.slice_image, path, index, kind)
        except JobFailure as exc:
            raise ApiError(404, exc.code, exc.message) from None
        if not file.is_file():
            raise ApiError(404, ErrorCode.NOT_FOUND, "图片不存在")
        return FileResponse(file, headers={"cache-control": "no-cache"})

    @router.post("/chapters/lettering", response_model=LetteringState, response_model_by_alias=True)
    async def lettering(body: LetteringRequest) -> LetteringState:
        """Where the texts of one slice are lettered (strip pixels), for the editor's handles."""
        try:
            return await run_in_threadpool(service.lettering, body.path, body.index, body.regions, body.fonts)
        except JobFailure as exc:
            raise ApiError(404, exc.code, exc.message) from None

    @router.post("/chapters/render")
    async def render(body: RenderRequest) -> Response:
        """A translated preview of one slice or band (JPEG), lettered by the engine."""
        try:
            image = await run_in_threadpool(
                service.render_preview, body.path, body.index, body.rows, body.regions, body.fonts
            )
        except JobFailure as exc:
            raise ApiError(404, exc.code, exc.message) from None
        return Response(image, media_type="image/jpeg")

    @router.post("/chapters/export", response_model=ExportStarted, response_model_by_alias=True, status_code=202)
    async def export(body: ExportRequest) -> ExportStarted:
        """Queue the export: every page with its translations and the product mark, into 译图."""
        try:
            job, output = await run_in_threadpool(
                service.start_export, body.path, body.format, body.quality, body.fonts, body.watermark
            )
        except JobBusy as exc:
            raise ApiError(409, ErrorCode.BUSY, f"job {exc} is already running for this chapter") from None
        except JobFailure as exc:
            raise ApiError(409, exc.code, exc.message) from None
        return ExportStarted(job=job, output=output)

    @router.post("/chapters/clean", response_model=JobStatus, response_model_by_alias=True, status_code=202)
    async def clean(body: ChapterRequest) -> JobStatus:
        """Queue text removal: one clean image per slice under `.comic_translate/clean/`."""
        try:
            return await run_in_threadpool(service.start_clean, body.path)
        except JobBusy as exc:
            raise ApiError(409, ErrorCode.BUSY, f"job {exc} is already running for this chapter") from None
        except JobFailure as exc:
            raise ApiError(409, exc.code, exc.message) from None

    @router.post("/chapters/job", response_model=JobStatus | None, response_model_by_alias=True)
    async def chapter_job(body: ChapterRequest) -> JobStatus | None:
        """The job running on this chapter, if any: the editor follows it again when reopened."""
        layout = await run_in_threadpool(service.layout, body.path)
        return service.jobs.active(layout.root)

    @router.get("/jobs/{job_id}", response_model=JobStatus, response_model_by_alias=True)
    def job(job_id: str) -> JobStatus:
        status = service.jobs.get(job_id)
        if status is None:
            raise HTTPException(404, f"no such job: {job_id}")
        return status

    @router.post("/jobs/{job_id}/cancel", response_model=JobStatus, response_model_by_alias=True)
    def cancel_job(job_id: str) -> JobStatus:
        """Stop a job at its next step (its results are not saved; the chapter stays as it was).
        The job then ends as failed with code `cancelled`."""
        status = service.jobs.cancel(job_id)
        if status is None:
            raise HTTPException(404, f"no such job: {job_id}")
        return status

    @router.get("/jobs/{job_id}/events")
    async def job_events(job_id: str) -> StreamingResponse:
        """Server-sent events: one `data:` JobStatus per change, closed after the final state."""
        if service.jobs.get(job_id) is None:
            raise HTTPException(404, f"no such job: {job_id}")

        async def stream() -> AsyncIterator[bytes]:
            version = -1
            while True:
                result = await run_in_threadpool(service.jobs.wait_change, job_id, version, _HEARTBEAT)
                if result is None:
                    return
                status, new_version = result
                if new_version == version:
                    yield b": keep-alive\n\n"
                    continue
                version = new_version
                payload = json.dumps(status.model_dump(by_alias=True, mode="json"), ensure_ascii=False)
                yield f"event: status\ndata: {payload}\n\n".encode()
                if status.state in (JobState.SUCCEEDED, JobState.FAILED):
                    return

        headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
        return StreamingResponse(stream(), media_type="text/event-stream", headers=headers)

    return router
