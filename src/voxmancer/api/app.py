"""FastAPI application for M2."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    Query,
    Request,
    UploadFile,
    WebSocket,
)
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from voxmancer import __version__
from voxmancer.analysis.manager import AnalysisManager
from voxmancer.analysis.models import SpeakerTurn, assign_speakers
from voxmancer.api.analysis import register_analysis_routes
from voxmancer.api.audio_access import (
    AudioFileResponse,
    AudioLeaseRegistry,
    redact_token_query,
)
from voxmancer.api.batches import register_batch_routes
from voxmancer.api.body_limit import BodyLimitMiddleware
from voxmancer.api.deps import (
    ADMIN,
    METRICS,
    READ,
    WRITE,
    Principal,
    authenticate_audio,
    get_auth_limiter,
    get_manager,
    get_registry,
    get_session,
    get_settings,
)
from voxmancer.api.errors import APIError, install_error_handlers
from voxmancer.api.live_ws import live_websocket
from voxmancer.api.playback import PlaybackTokenStore
from voxmancer.api.schemas import (
    CapabilitiesOut,
    HistoricalStats,
    JobCreated,
    JobList,
    JobOut,
    KeyCreate,
    KeyCreated,
    KeyOut,
    LiveConfigOut,
    LiveLimitsOut,
    LiveTicketOut,
    PlaybackTokenOut,
    ResidentSettingsOut,
    ResultEdit,
    ResultOut,
    RetainedStats,
    SegmentOut,
    StatsOut,
    WordOut,
)
from voxmancer.api.search_api import register_search_routes
from voxmancer.api.templates_api import register_template_routes
from voxmancer.db import create_engine, create_sessionmaker, init_db, require_schema
from voxmancer.engines.registry import EngineNotFound, EngineRegistry, build_registry
from voxmancer.export.templates import (
    BUILTIN_TEMPLATES,
    ExportContext,
    TemplateDefinition,
)
from voxmancer.export.templates import (
    render as render_template,
)
from voxmancer.export.writers import to_json, to_markdown, to_srt, to_txt, to_vtt
from voxmancer.gpu import GpuSnapshot, GpuUnavailable
from voxmancer.instance_lock import InstanceLock
from voxmancer.jobs.aggregates import aggregate_snapshot, reconcile_all
from voxmancer.jobs.manager import JobManager
from voxmancer.jobs.state import ACTIVE_STATUSES, InvalidTransition, JobStatus
from voxmancer.live.manager import LiveSessionManager, make_ticket_store
from voxmancer.live.persist import LivePersister
from voxmancer.live.protocol import PROTOCOL_NAME, PROTOCOL_VERSION
from voxmancer.live.tickets import TicketError
from voxmancer.memory_probe import MemoryProbe, start_tracemalloc_if_requested
from voxmancer.metrics import mark_system_metrics_unavailable, update_system_metrics
from voxmancer.models import (
    EngineInfo,
    Segment,
    TranscriptionResult,
    UnsupportedLanguageError,
    Word,
    WordTimestampsInfo,
)
from voxmancer.models_db import (
    AnalysisJob,
    ApiKey,
    Artifact,
    AudioAsset,
    ExportTemplate,
    Job,
    JobStatEvent,
)
from voxmancer.models_db import Segment as DbSegment
from voxmancer.models_db import Word as DbWord
from voxmancer.observability import (
    DATA_DIR_KINDS,
    SystemSampler,
    SystemSnapshot,
    unavailable_snapshot,
)
from voxmancer.retention import cleanup_orphans, run_sweeper
from voxmancer.search import ensure_index
from voxmancer.security import generate_key, hash_key, parse_scopes
from voxmancer.settings import ResidentPreference, Settings
from voxmancer.storage import PayloadTooLarge, StoredUpload, store_upload

log = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI(title="Voxmancer", version=__version__, docs_url="/docs", redoc_url=None)
    app.state.settings = settings or Settings()
    # Start tracing before the app builds its state when the probe is enabled,
    # so retained allocations are attributable from the beginning.
    start_tracemalloc_if_requested(app.state.settings.memory_probe_path)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        cfg: Settings = app.state.settings
        cfg.ensure_dirs()
        engine = create_engine(cfg)
        sessionmaker = create_sessionmaker(engine)
        if cfg.test_mode:
            await init_db(engine)
        else:
            await require_schema(engine, cfg)
        lock = InstanceLock(cfg.data_dir / ".scheduler.lock")
        lock.acquire()
        app.state.instance_lock = lock
        app.state.auth_semaphore = asyncio.Semaphore(cfg.auth_max_concurrent_ops)
        registry = build_registry(cfg)
        manager = JobManager(cfg, sessionmaker, registry)
        app.state.db_engine = engine
        app.state.sessionmaker = sessionmaker
        app.state.registry = registry
        app.state.manager = manager
        app.state.sampler = SystemSampler(data_dir=cfg.data_dir)
        app.state.playback_tokens = PlaybackTokenStore()
        app.state.audio_leases = AudioLeaseRegistry()
        app.state.live_tickets = make_ticket_store(cfg)
        app.state.live_manager = LiveSessionManager(
            cfg,
            registry,
            manager,
            manager,
            app.state.live_tickets,
            persister=LivePersister(sessionmaker),
        )
        app.state.analysis_manager = AnalysisManager(
            cfg, sessionmaker, blocking_runner=manager.run_blocking
        )
        async with sessionmaker() as session:
            app.state.search_mode = await ensure_index(session)

        if cfg.auth_is_required:
            async with sessionmaker() as session:
                count = await session.scalar(select(func.count()).select_from(ApiKey))
            if not count:
                raise RuntimeError(
                    "authentication is required but no API keys exist; "
                    "create one with: voxmancer keys create --name admin --scopes read,write,admin"
                )

        # Startup cleanup runs before the scheduler accepts work and before
        # Uvicorn starts serving requests.
        await cleanup_orphans(sessionmaker, cfg)
        # Backfill the all-time aggregate for terminal jobs that predate it.
        async with sessionmaker() as session:
            await reconcile_all(session)
        await manager.start()
        await app.state.live_manager.start()
        await app.state.analysis_manager.start()
        sweeper = asyncio.create_task(
            run_sweeper(sessionmaker, cfg, app.state.audio_leases),
            name="retention-sweeper",
        )
        app.state.sweeper = sweeper
        probe: MemoryProbe | None = None
        if cfg.memory_probe_path is not None:

            def _long_lived() -> dict[str, int]:
                values = manager.diagnostics()
                values["playback_tokens"] = len(app.state.playback_tokens)
                values["audio_leases"] = len(app.state.audio_leases)
                return values

            probe = MemoryProbe(
                cfg.memory_probe_path,
                interval_s=cfg.memory_probe_interval_s,
                data_dir=cfg.data_dir,
                long_lived=_long_lived,
            )
            probe.start()
            app.state.memory_probe = probe
        try:
            yield
        finally:
            if probe is not None:
                await probe.stop()
            await app.state.live_manager.stop()
            await app.state.analysis_manager.stop()
            sweeper.cancel()
            await asyncio.gather(sweeper, return_exceptions=True)
            await manager.stop()
            await asyncio.to_thread(registry.close)
            await engine.dispose()
            if manager.active_processes:
                log.error(
                    "not releasing the instance lock: %d blocking task(s) are still active",
                    manager.active_processes,
                )
            else:
                app.state.instance_lock.release()

    app.router.lifespan_context = lifespan
    app.add_middleware(
        BodyLimitMiddleware,
        max_body_bytes=app.state.settings.max_body_bytes,
    )
    install_error_handlers(app)
    _register_routes(app)
    register_analysis_routes(app)
    register_batch_routes(app)
    register_search_routes(app)
    register_template_routes(app)
    _mount_frontend(app, app.state.settings.web_dir or packaged_web_dir())
    return app


def packaged_web_dir() -> Path | None:
    """Return the frontend bundled in the installed wheel, if present.

    Source checkouts serve ``VOXMANCER_WEB_DIR`` (``web/dist``) explicitly; an
    installed wheel carries the built SPA under ``voxmancer/webdist`` so the UI
    works without the repository.
    """
    try:
        from importlib.resources import files

        candidate = Path(str(files("voxmancer") / "webdist"))
    except Exception:  # pragma: no cover - importlib/package edge cases
        return None
    return candidate if (candidate / "index.html").is_file() else None


def _mount_frontend(app: FastAPI, web_dir: Path | None) -> None:
    """Serve a built SPA same-origin without shadowing the API."""
    if web_dir is None:
        return
    root = web_dir.resolve()
    index = root / "index.html"
    if not index.is_file():
        return
    assets = root / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def _spa(full_path: str) -> Response:
        first = full_path.split("/", 1)[0]
        if first in {"api", "v1", "health", "ready", "metrics", "docs", "openapi.json"}:
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        candidate = (root / full_path).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            return FileResponse(index)
        if candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(index)


def _register_routes(app: FastAPI) -> None:
    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready")
    async def ready(
        request: Request,
        registry: EngineRegistry = Depends(get_registry),
    ) -> JSONResponse:
        engines: list[dict[str, Any]] = []
        ok = True
        for engine in registry.capabilities():
            health: dict[str, Any] = {"ok": True}
            implementation = registry.get(engine.id)
            checker = getattr(implementation, "health", None)
            if callable(checker):
                health = dict(checker())
            ok = ok and bool(health.get("ok", True))
            engines.append({"id": engine.id, "health": health})
        return JSONResponse(
            status_code=200 if ok else 503,
            content={"ready": ok, "engines": engines},
        )

    @app.get("/metrics")
    async def metrics(request: Request, _: Principal = Depends(METRICS)) -> Response:
        sampler = _sampler(request)
        if sampler is None:
            mark_system_metrics_unavailable("sampler_not_initialised")
        else:
            try:
                update_system_metrics(sampler.sample())
            except Exception:
                # A scrape must never fail because a host metric could not be
                # read; report the source as unavailable instead.
                log.exception("system sampling failed; exporting unavailable metrics")
                mark_system_metrics_unavailable("sampling_error")
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/api/v1/engines", response_model=list[CapabilitiesOut])
    async def list_engines(
        registry: EngineRegistry = Depends(get_registry),
        _: Principal = Depends(READ),
    ) -> list[CapabilitiesOut]:
        return [
            CapabilitiesOut(
                id=c.id,
                models=list(c.models),
                languages=list(c.languages),
                transcript_modes=list(c.transcript_modes),
                segment_timestamps=c.segment_timestamps,
                word_timestamps=c.word_timestamps,
                word_resolution_ms=c.word_resolution_ms,
                native_streaming=c.native_streaming,
                max_concurrency=c.max_concurrency,
                device=c.device,
            )
            for c in registry.capabilities()
        ]

    @app.post("/api/v1/live/tickets", status_code=201, response_model=LiveTicketOut)
    async def create_live_ticket(
        request: Request,
        principal: Principal = Depends(WRITE),
    ) -> LiveTicketOut:
        try:
            token, expires = request.app.state.live_tickets.issue(principal.id)
        except TicketError as exc:
            raise APIError(429, exc.code, exc.message) from exc
        return LiveTicketOut(ticket=token, expires_at=expires, protocol_version=PROTOCOL_VERSION)

    @app.get("/api/v1/live/config", response_model=LiveConfigOut)
    async def live_config(
        settings: Settings = Depends(get_settings),
        registry: EngineRegistry = Depends(get_registry),
        _: Principal = Depends(READ),
    ) -> LiveConfigOut:
        return LiveConfigOut(
            protocol=PROTOCOL_NAME,
            version=PROTOCOL_VERSION,
            sample_rate=16_000,
            channels=1,
            format="s16le",
            frame_ms_min=settings.live_min_frame_ms,
            frame_ms_max=settings.live_max_frame_ms,
            partials_default=settings.live_partials_default,
            limits=LiveLimitsOut(
                max_sessions=settings.live_max_sessions,
                max_session_s=settings.live_session_timeout_s,
                max_frame_ms=settings.live_max_frame_ms,
                max_frame_bytes=settings.live_max_frame_bytes,
                buffer_s=settings.live_buffer_seconds,
                max_segment_queue=settings.live_max_segment_queue,
                max_pending_tickets=settings.live_max_pending_tickets,
                max_tickets_per_principal=settings.live_max_tickets_per_principal,
                max_consumed_tickets=settings.live_max_consumed_tickets,
                max_pending_connections=settings.live_max_pending_connections,
                send_timeout_s=settings.live_send_timeout_s,
            ),
            vad={
                "kind": settings.live_vad,
                "threshold": (
                    settings.live_silero_threshold
                    if settings.live_vad == "silero"
                    else settings.live_vad_threshold
                ),
                "min_speech_ms": settings.live_vad_min_speech_ms,
                "min_silence_ms": settings.live_vad_min_silence_ms,
                "pre_roll_ms": settings.live_vad_pre_roll_ms,
                "post_roll_ms": settings.live_vad_post_roll_ms,
                "max_segment_s": settings.live_segment_max_s,
            },
            engines=[
                CapabilitiesOut(
                    id=c.id,
                    models=list(c.models),
                    languages=list(c.languages),
                    transcript_modes=list(c.transcript_modes),
                    segment_timestamps=c.segment_timestamps,
                    word_timestamps=c.word_timestamps,
                    word_resolution_ms=c.word_resolution_ms,
                    native_streaming=c.native_streaming,
                    max_concurrency=c.max_concurrency,
                    device=c.device,
                )
                for c in registry.capabilities()
            ],
        )

    @app.websocket("/api/v1/live")
    async def live_socket(websocket: WebSocket) -> None:
        await live_websocket(websocket)

    @app.post("/api/v1/jobs", status_code=202, response_model=JobCreated)
    async def create_job(
        request: Request,
        file: Annotated[UploadFile, File(...)],
        engine_id: Annotated[str | None, Form()] = None,
        model: Annotated[str | None, Form()] = None,
        language: Annotated[str | None, Form()] = None,
        transcript_mode: Annotated[str, Form()] = "verbatim",
        word_timestamps: Annotated[bool, Form()] = True,
        priority: Annotated[int, Form(ge=-10, le=10)] = 0,
        session: AsyncSession = Depends(get_session),
        settings: Settings = Depends(get_settings),
        registry: EngineRegistry = Depends(get_registry),
        manager: JobManager = Depends(get_manager),
        _: Principal = Depends(WRITE),
    ) -> JobCreated:
        async with manager.admission_lock:
            await _ensure_capacity(session, settings)
            job, upload_path = await _create_job(
                request=request,
                file=file,
                session=session,
                settings=settings,
                registry=registry,
                engine_id=engine_id,
                model=model,
                language=language,
                transcript_mode=transcript_mode,
                word_timestamps=word_timestamps,
                priority=priority,
            )
            try:
                await session.commit()
            except Exception:
                upload_path.unlink(missing_ok=True)
                raise
        await manager.enqueue(job.id, priority)
        return JobCreated(id=job.id, status=job.status)

    @app.get("/api/v1/jobs", response_model=JobList)
    async def list_jobs(
        status_filter: Annotated[str | None, Query(alias="status")] = None,
        limit: int = 50,
        offset: int = 0,
        session: AsyncSession = Depends(get_session),
        _: Principal = Depends(READ),
    ) -> JobList:
        limit = max(1, min(limit, 200))
        query = select(Job)
        count_query = select(func.count()).select_from(Job)
        if status_filter:
            query = query.where(Job.status == status_filter)
            count_query = count_query.where(Job.status == status_filter)
        total = await session.scalar(count_query) or 0
        rows = await session.scalars(
            query.order_by(Job.created_at.desc()).offset(offset).limit(limit)
        )
        return JobList(items=[_job_out(job) for job in rows], total=int(total))

    @app.get("/api/v1/jobs/{job_id}", response_model=JobOut)
    async def get_job(
        job_id: str,
        session: AsyncSession = Depends(get_session),
        _: Principal = Depends(READ),
    ) -> JobOut:
        return _job_out(await _get_job(session, job_id))

    @app.get("/api/v1/jobs/{job_id}/result", response_model=ResultOut)
    async def get_result(
        job_id: str,
        session: AsyncSession = Depends(get_session),
        _: Principal = Depends(READ),
    ) -> ResultOut:
        job = await _get_job(session, job_id)
        if JobStatus(job.status) is not JobStatus.COMPLETED:
            raise APIError(409, "job_not_completed", "the job has not completed")
        if job.result_expired:
            raise APIError(410, "result_expired", "the transcript has expired")
        return await _result_out(session, job)

    @app.patch("/api/v1/jobs/{job_id}/result", response_model=ResultOut)
    async def edit_result(
        job_id: str,
        payload: ResultEdit,
        session: AsyncSession = Depends(get_session),
        _: Principal = Depends(WRITE),
    ) -> ResultOut:
        job = await _get_job(session, job_id)
        if JobStatus(job.status) is not JobStatus.COMPLETED:
            raise APIError(409, "job_not_completed", "the job has not completed")
        if job.result_expired:
            raise APIError(410, "result_expired", "the transcript has expired")

        rows = await session.scalars(select(DbSegment).where(DbSegment.job_id == job_id))
        by_index = {row.idx: row for row in rows}
        seen: set[int] = set()
        for edit in payload.segments:
            if edit.index in seen:
                raise APIError(422, "duplicate_segment", "segment indexes must be unique")
            row = by_index.get(edit.index)
            if row is None:
                raise APIError(422, "unknown_segment", f"segment {edit.index} does not exist")
            row.text_edited = None if edit.text == row.text_raw else edit.text
            seen.add(edit.index)
        if payload.segments:
            # Historical derived results are not overwritten; they are marked
            # stale so the UI can ask for a fresh analysis of the edited text.
            await session.execute(
                update(AnalysisJob)
                .where(AnalysisJob.job_id == job_id, AnalysisJob.status == "succeeded")
                .values(stale=True)
            )
        await session.commit()
        return await _result_out(session, job)

    @app.get("/api/v1/jobs/{job_id}/audio")
    async def get_audio(
        job_id: str,
        request: Request,
        token: Annotated[str | None, Query(max_length=512)] = None,
        session: AsyncSession = Depends(get_session),
        settings: Settings = Depends(get_settings),
    ) -> Response:
        # The token is only ever sent by the browser's media element; remove it
        # from the scope the access log reads before anything can log it.
        if token is not None:
            redact_token_query(request.scope)
        await authenticate_audio(request, session, settings, token)
        job = await _get_job(session, job_id)
        audio, path = await _available_audio(session, job)
        leases: AudioLeaseRegistry = request.app.state.audio_leases
        lease_key = leases.acquire(path)
        try:
            audio.last_accessed_at = datetime.now(UTC)
            await session.commit()
        except Exception:
            leases.release(lease_key)
            raise
        return AudioFileResponse(
            path,
            media_type=audio.mime or "application/octet-stream",
            headers={"Cache-Control": "private, no-store", "Accept-Ranges": "bytes"},
            lease_registry=leases,
            lease_key=lease_key,
        )

    @app.post("/api/v1/jobs/{job_id}/audio-token", response_model=PlaybackTokenOut)
    async def issue_audio_token(
        job_id: str,
        request: Request,
        session: AsyncSession = Depends(get_session),
        _principal: Principal = Depends(READ),
    ) -> PlaybackTokenOut:
        """Mint a short-lived, single-job playback URL for the media element."""
        job = await _get_job(session, job_id)
        audio, _ = await _available_audio(session, job)
        # Touch the asset so the retention sweep treats this as active access.
        audio.last_accessed_at = datetime.now(UTC)
        await session.commit()
        store: PlaybackTokenStore = request.app.state.playback_tokens
        grant, expires_at = store.issue(job.id)
        # The path is relative so it works same-origin and with a custom base URL.
        return PlaybackTokenOut(
            token=grant,
            expires_at=expires_at,
            url=f"/api/v1/jobs/{job.id}/audio?token={grant}",
        )

    @app.post("/api/v1/jobs/{job_id}/cancel", status_code=202, response_model=JobOut)
    async def cancel_job(
        job_id: str,
        session: AsyncSession = Depends(get_session),
        manager: JobManager = Depends(get_manager),
        _: Principal = Depends(WRITE),
    ) -> JobOut:
        try:
            await manager.cancel(job_id)
        except LookupError as exc:
            raise APIError(404, "job_not_found", "job not found") from exc
        except InvalidTransition as exc:
            raise APIError(409, "job_terminal", str(exc)) from exc
        session.expire_all()
        return _job_out(await _get_job(session, job_id))

    @app.delete("/api/v1/jobs/{job_id}", status_code=204)
    async def delete_job(
        job_id: str,
        request: Request,
        session: AsyncSession = Depends(get_session),
        _: Principal = Depends(WRITE),
    ) -> Response:
        job = await _get_job(session, job_id)
        if JobStatus(job.status) in ACTIVE_STATUSES:
            raise APIError(409, "job_active", "cannot delete an active job")
        active_analysis = await session.scalar(
            select(AnalysisJob.id).where(
                AnalysisJob.job_id == job_id,
                AnalysisJob.status.in_(["queued", "running"]),
            )
        )
        if active_analysis is not None:
            raise APIError(
                409,
                "job_analysis_active",
                "cancel the running analyses before deleting this job",
            )
        audio = await session.get(AudioAsset, job.audio_id) if job.audio_id else None
        leases: AudioLeaseRegistry = request.app.state.audio_leases
        if audio is not None and audio.path and leases.is_active(audio.path):
            raise APIError(409, "audio_in_use", "the audio is being played back")
        artifacts = await session.scalars(select(Artifact).where(Artifact.job_id == job_id))
        for artifact in artifacts:
            if not _unlink(artifact.path):
                raise APIError(500, "file_delete_failed", "could not delete an artifact")
        if audio is not None and audio.path and not _unlink(audio.path):
            raise APIError(500, "file_delete_failed", "could not delete the audio file")

        removed = await session.execute(
            delete(Job).where(
                Job.id == job_id,
                Job.status.in_(
                    [JobStatus.COMPLETED.value, JobStatus.FAILED.value, JobStatus.CANCELLED.value]
                ),
            )
        )
        if not getattr(removed, "rowcount", 0):
            raise APIError(409, "job_active", "the job changed state while deleting")
        if audio is not None:
            await session.execute(delete(AudioAsset).where(AudioAsset.id == audio.id))
        await session.commit()
        return Response(status_code=204)

    @app.get("/api/v1/jobs/{job_id}/export/{fmt}")
    async def export_job(
        job_id: str,
        fmt: str,
        template: Annotated[str | None, Query(max_length=64)] = None,
        speakers: bool = Query(default=False),
        start: float | None = Query(default=None, ge=0),
        end: float | None = Query(default=None, ge=0),
        indices: str | None = Query(default=None, max_length=4000),
        session: AsyncSession = Depends(get_session),
        _: Principal = Depends(READ),
    ) -> Response:
        job = await _get_job(session, job_id)
        if JobStatus(job.status) is not JobStatus.COMPLETED:
            raise APIError(409, "job_not_completed", "the job has not completed")
        if job.result_expired:
            raise APIError(410, "result_expired", "the transcript has expired")
        result = await _build_result(session, job)
        result = _select_result(result, start, end, indices)
        definition = await _resolve_template(session, template)
        if definition is not None or fmt == "html":
            if definition is None:
                definition = TemplateDefinition.validate_definition(BUILTIN_TEMPLATES["default"])
                definition = definition.model_copy(update={"format": "html"})
            context = await _build_export_context(session, job, result)
            content = render_template(definition, context)
            media = {
                "html": "text/html; charset=utf-8",
                "md": "text/markdown; charset=utf-8",
                "txt": "text/plain; charset=utf-8",
            }[definition.format]
            return Response(
                content,
                media_type=media,
                headers={
                    "Content-Disposition": (f'attachment; filename="{job.id}.{definition.format}"')
                },
            )

        writers = {
            "txt": (to_txt, "text/plain; charset=utf-8", "txt"),
            "json": (to_json, "application/json", "json"),
            "srt": (to_srt, "application/x-subrip; charset=utf-8", "srt"),
            "vtt": (to_vtt, "text/vtt; charset=utf-8", "vtt"),
            "md": (to_markdown, "text/markdown; charset=utf-8", "md"),
        }
        if fmt not in writers:
            raise APIError(422, "unsupported_format", f"unknown export format '{fmt}'")
        if speakers and fmt in {"srt", "vtt"}:
            context = await _build_export_context(session, job, result)
            result = _with_speaker_prefix(result, context.speaker_by_segment)
        writer, media_type, extension = writers[fmt]
        return Response(
            writer(result),
            media_type=media_type,
            headers={"Content-Disposition": f'attachment; filename="{job.id}.{extension}"'},
        )

    @app.put("/api/v1/settings/resident", response_model=ResidentSettingsOut)
    async def set_resident_timeout(
        preference: ResidentPreference,
        registry: EngineRegistry = Depends(get_registry),
        _: Principal = Depends(ADMIN),
    ) -> ResidentSettingsOut:
        resident = registry.resident
        if resident is None:
            raise APIError(409, "resident_unavailable", "resident mode is not active")
        try:
            await asyncio.to_thread(resident.idle_timeout.save, preference)
        except OSError as exc:
            raise APIError(503, "settings_write_failed", "cannot persist settings") from exc
        result = _resident_settings(registry, editable=True)
        assert result is not None
        return result

    @app.get("/api/v1/system")
    async def system(
        request: Request,
        settings: Settings = Depends(get_settings),
        registry: EngineRegistry = Depends(get_registry),
        manager: JobManager = Depends(get_manager),
        principal: Principal = Depends(READ),
    ) -> dict[str, Any]:
        sampler = _sampler(request)
        snapshot = _safe_sample(sampler)
        return {
            "version": __version__,
            "host": settings.host,
            "auth_required": settings.auth_is_required,
            "engines": registry.ids(),
            "resident": _resident_settings(registry, editable="admin" in principal.scopes),
            "queue_depth": manager.queue.qsize(),
            "live": request.app.state.live_manager.summary(),
            "analysis": await request.app.state.analysis_manager.summary(),
            "llm": {
                **request.app.state.analysis_manager.llm_info(),
                "editable": "admin" in principal.scopes,
                "nan_key_available": "admin" in principal.scopes
                and request.app.state.analysis_manager.providers.nan_key_available,
            },
            "diarization": request.app.state.analysis_manager.diarization_info(),
            "search": {"mode": getattr(request.app.state, "search_mode", "like")},
            "resources": _resources_payload(snapshot),
            "metrics": {
                "prometheus": "/metrics",
                "availability": dict(snapshot.availability),
            },
            "limits": {
                "max_upload_bytes": settings.max_upload_bytes,
                "max_multipart_overhead_bytes": settings.max_multipart_overhead_bytes,
                "max_body_bytes": settings.max_body_bytes,
                "max_duration_s": settings.max_duration_s,
                "max_pending_jobs": settings.max_pending_jobs,
                "max_concurrent_jobs": settings.max_concurrent_jobs,
                "inference_timeout_s": settings.inference_timeout_s,
                "request_timeout_s": settings.request_timeout_s,
            },
            "retention": {
                "audio_s": settings.retention_audio_s,
                "transcript_s": settings.retention_transcript_s,
                "artifact_s": settings.retention_artifact_s,
                "sweep_s": settings.retention_sweep_s,
            },
        }

    @app.get("/api/v1/stats", response_model=StatsOut)
    async def stats(
        session: AsyncSession = Depends(get_session),
        manager: JobManager = Depends(get_manager),
        _: Principal = Depends(READ),
    ) -> StatsOut:
        rows = await session.execute(select(Job.status, func.count()).group_by(Job.status))
        by_status = {str(status): int(count) for status, count in rows.all()}
        total = sum(by_status.values())
        audio_seconds = await session.scalar(
            select(func.coalesce(func.sum(Job.audio_duration_s), 0.0)).where(
                Job.status == JobStatus.COMPLETED.value
            )
        )
        average_rtf = await session.scalar(
            select(func.avg(Job.rtf)).where(
                Job.status == JobStatus.COMPLETED.value,
                Job.rtf.is_not(None),
            )
        )
        # rtf * audio_duration_s is exactly the inference time spent on that job,
        # so the same sum gives both the duration-weighted RTF and total engine
        # seconds. Only jobs with usable duration and rtf contribute.
        weighted_numerator = await session.scalar(
            select(func.sum(Job.rtf * Job.audio_duration_s)).where(
                Job.status == JobStatus.COMPLETED.value,
                Job.rtf.is_not(None),
                Job.audio_duration_s.is_not(None),
                Job.audio_duration_s > 0,
            )
        )
        weighted_denominator = await session.scalar(
            select(func.sum(Job.audio_duration_s)).where(
                Job.status == JobStatus.COMPLETED.value,
                Job.rtf.is_not(None),
                Job.audio_duration_s.is_not(None),
                Job.audio_duration_s > 0,
            )
        )
        cutoff = datetime.now(UTC) - timedelta(hours=24)
        completed_24h = await session.scalar(
            select(func.count())
            .select_from(Job)
            .where(Job.status == JobStatus.COMPLETED.value, Job.finished_at >= cutoff)
        )
        failed_24h = await session.scalar(
            select(func.count())
            .select_from(Job)
            .where(Job.status == JobStatus.FAILED.value, Job.finished_at >= cutoff)
        )
        weighted_rtf = (
            float(weighted_numerator) / float(weighted_denominator)
            if weighted_numerator is not None and weighted_denominator
            else None
        )
        retained = RetainedStats(
            total_jobs=total,
            by_status=by_status,
            audio_seconds=float(audio_seconds or 0.0),
            average_rtf=float(average_rtf) if average_rtf is not None else None,
            weighted_rtf=weighted_rtf,
            inference_seconds=float(weighted_numerator or 0.0),
            completed_last_24h=int(completed_24h or 0),
            failed_last_24h=int(failed_24h or 0),
        )
        historical = await _historical_stats(session, cutoff)
        return StatsOut(
            total_jobs=retained.total_jobs,
            by_status=retained.by_status,
            audio_seconds=retained.audio_seconds,
            average_rtf=retained.average_rtf,
            weighted_rtf=retained.weighted_rtf,
            inference_seconds=retained.inference_seconds,
            queue_depth=manager.queue.qsize(),
            completed_last_24h=retained.completed_last_24h,
            failed_last_24h=retained.failed_last_24h,
            retained=retained,
            historical=historical,
        )

    # -- API keys -----------------------------------------------------

    @app.post("/api/v1/keys", status_code=201, response_model=KeyCreated)
    async def create_key(
        payload: KeyCreate,
        request: Request,
        session: AsyncSession = Depends(get_session),
        _: Principal = Depends(ADMIN),
    ) -> KeyCreated:
        scopes = parse_scopes(",".join(payload.scopes))
        full_key, prefix = generate_key()
        async with get_auth_limiter(request):
            key_hash = await asyncio.to_thread(hash_key, full_key)
        record = ApiKey(
            id=uuid.uuid4().hex,
            name=payload.name,
            prefix=prefix,
            key_hash=key_hash,
            scopes=",".join(sorted(scopes)),
        )
        session.add(record)
        await session.commit()
        return KeyCreated(
            id=record.id,
            name=record.name,
            key=full_key,
            scopes=sorted(scopes),
            created_at=_utc(record.created_at),
        )

    @app.get("/api/v1/keys", response_model=list[KeyOut])
    async def list_keys(
        session: AsyncSession = Depends(get_session),
        _: Principal = Depends(ADMIN),
    ) -> list[KeyOut]:
        rows = await session.scalars(select(ApiKey).order_by(ApiKey.created_at.desc()))
        return [
            KeyOut(
                id=key.id,
                name=key.name,
                scopes=sorted(part for part in key.scopes.split(",") if part),
                created_at=_utc(key.created_at),
                last_used_at=_utc_opt(key.last_used_at),
                revoked_at=_utc_opt(key.revoked_at),
            )
            for key in rows
        ]

    @app.delete("/api/v1/keys/{key_id}", status_code=204)
    async def revoke_key(
        key_id: str,
        session: AsyncSession = Depends(get_session),
        _: Principal = Depends(ADMIN),
    ) -> Response:
        key = await session.get(ApiKey, key_id)
        if key is None:
            raise APIError(404, "key_not_found", "key not found")
        key.revoked_at = datetime.now(UTC)
        await session.commit()
        return Response(status_code=204)

    @app.post("/api/v1/keys/{key_id}/rotate", response_model=KeyCreated)
    async def rotate_key(
        key_id: str,
        request: Request,
        session: AsyncSession = Depends(get_session),
        _: Principal = Depends(ADMIN),
    ) -> KeyCreated:
        old = await session.get(ApiKey, key_id)
        if old is None:
            raise APIError(404, "key_not_found", "key not found")
        scopes = parse_scopes(old.scopes)
        full_key, prefix = generate_key()
        async with get_auth_limiter(request):
            key_hash = await asyncio.to_thread(hash_key, full_key)
        new = ApiKey(
            id=uuid.uuid4().hex,
            name=old.name,
            prefix=prefix,
            key_hash=key_hash,
            scopes=old.scopes,
        )
        old.revoked_at = datetime.now(UTC)
        session.add(new)
        await session.commit()
        return KeyCreated(
            id=new.id,
            name=new.name,
            key=full_key,
            scopes=sorted(scopes),
            created_at=_utc(new.created_at),
        )

    # -- OpenAI-compatible transcription ------------------------------

    @app.post("/v1/audio/transcriptions")
    async def openai_transcriptions(
        request: Request,
        file: Annotated[UploadFile, File(...)],
        model: Annotated[str, Form()],
        language: Annotated[str | None, Form()] = None,
        prompt: Annotated[str | None, Form()] = None,
        hotwords: Annotated[str | None, Form()] = None,
        temperature: Annotated[float, Form()] = 0.0,
        response_format: Annotated[str, Form()] = "json",
        stream: Annotated[bool, Form()] = False,
        timestamp_granularities: Annotated[
            list[str] | None, Form(alias="timestamp_granularities[]")
        ] = None,
        session: AsyncSession = Depends(get_session),
        settings: Settings = Depends(get_settings),
        registry: EngineRegistry = Depends(get_registry),
        manager: JobManager = Depends(get_manager),
        _: Principal = Depends(WRITE),
    ) -> Response:
        granularities = timestamp_granularities or []
        engine, resolved_model = _resolve_engine(registry, None, model, language)
        _validate_openai_params(
            engine_id=engine.id,
            prompt=prompt,
            hotwords=hotwords,
            temperature=temperature,
            stream=stream,
            response_format=response_format,
            granularities=granularities,
            supports_words=engine.capabilities.word_timestamps,
        )
        async with manager.admission_lock:
            await _ensure_capacity(session, settings)
            job, upload_path = await _create_job(
                request=request,
                file=file,
                session=session,
                settings=settings,
                registry=registry,
                engine_id=engine.id,
                model=resolved_model,
                language=language,
                transcript_mode="verbatim",
                word_timestamps="word" in granularities,
            )
            try:
                await session.commit()
            except Exception:
                upload_path.unlink(missing_ok=True)
                raise
        job_id = job.id
        await manager.enqueue(job_id)
        await session.close()

        status = await manager.wait_for_terminal(job_id, settings.request_timeout_s)
        if status is None or status not in {
            JobStatus.COMPLETED,
            JobStatus.FAILED,
            JobStatus.CANCELLED,
        }:
            raise APIError(
                504,
                "request_timeout",
                f"transcription is still running as job {job_id}; poll /api/v1/jobs/{job_id}",
            )
        async with manager.sessionmaker() as read_session:
            job = await _get_job(read_session, job_id)
            if status is JobStatus.FAILED:
                code = job.error_code or "inference_error"
                status_code = 504 if code == "engine_timeout" else 422
                raise APIError(status_code, code, job.error_message or "inference failed")
            if status is not JobStatus.COMPLETED:
                raise APIError(409, "job_not_completed", f"job ended as {status}")
            result = await _build_result(read_session, job)
        return _format_openai(result, response_format, "word" in granularities)


# -- helpers ----------------------------------------------------------


def _sampler(request: Request) -> SystemSampler | None:
    sampler = getattr(request.app.state, "sampler", None)
    return sampler if isinstance(sampler, SystemSampler) else None


def _safe_sample(sampler: SystemSampler | None) -> SystemSnapshot:
    if sampler is None:
        return unavailable_snapshot("sampler_not_initialised")
    try:
        return sampler.sample()
    except Exception:
        log.exception("system sampling failed; reporting unavailable resources")
        return unavailable_snapshot("sampling_error")


def _resources_payload(snapshot: SystemSnapshot) -> dict[str, Any]:
    data = snapshot.data_dir_bytes
    return {
        "cpu_utilization": snapshot.cpu_utilization,
        "process_rss_bytes": snapshot.process_rss_bytes,
        "inference_rss_bytes": snapshot.inference_rss_bytes,
        "pipeline_rss_bytes": snapshot.pipeline_rss_bytes,
        "ffmpeg_rss_bytes": snapshot.ffmpeg_rss_bytes,
        "memory": {
            "total_bytes": snapshot.memory_total_bytes,
            "available_bytes": snapshot.memory_available_bytes,
        },
        "disk": {
            "utilization": snapshot.disk_utilization,
            "data_dir_bytes": None
            if data is None
            else {kind: getattr(data, kind) for kind in DATA_DIR_KINDS},
        },
        "temperature_celsius": [
            {"sensor": reading.sensor, "celsius": reading.celsius}
            for reading in snapshot.temperatures
        ],
        "energy_joules": snapshot.energy_joules,
        "gpu": _gpu_payload(snapshot.gpu),
        "available": dict(snapshot.availability),
        "unavailable_reason": dict(snapshot.unavailable_reasons),
    }


def _gpu_payload(gpu: GpuSnapshot | GpuUnavailable | None) -> list[dict[str, Any]]:
    if gpu is None:
        return []
    if isinstance(gpu, GpuUnavailable):
        return [
            {
                "vendor": gpu.vendor,
                "device": gpu.device,
                "available": False,
                "reason": gpu.reason,
                "detail": gpu.detail,
                "metrics": None,
            }
        ]
    return [
        {
            "vendor": gpu.vendor,
            "device": gpu.device,
            "available": True,
            "reason": None,
            "detail": None,
            "metrics": {
                "memory_used_bytes": gpu.memory_used_bytes,
                "memory_total_bytes": gpu.memory_total_bytes,
                "utilization_ratio": gpu.utilization_ratio,
                "temperature_celsius": gpu.temperature_celsius,
                "power_watts": gpu.power_watts,
                "source": gpu.source,
            },
        }
    ]


async def _get_job(session: AsyncSession, job_id: str) -> Job:
    job = await session.get(Job, job_id)
    if job is None:
        raise APIError(404, "job_not_found", "job not found")
    return job


async def _available_audio(session: AsyncSession, job: Job) -> tuple[AudioAsset, str]:
    if job.audio_id is None:
        raise APIError(410, "audio_expired", "the audio is no longer available")
    audio = await session.get(AudioAsset, job.audio_id)
    if audio is None or not audio.path:
        raise APIError(410, "audio_expired", "the audio is no longer available")
    path = Path(audio.path)
    if not path.is_file():
        raise APIError(410, "audio_expired", "the audio is no longer available")
    return audio, str(path)


async def _historical_stats(session: AsyncSession, cutoff: datetime) -> HistoricalStats:
    aggregate = await aggregate_snapshot(session)
    completed_24h = await session.scalar(
        select(func.count())
        .select_from(JobStatEvent)
        .where(JobStatEvent.status == JobStatus.COMPLETED.value, JobStatEvent.counted_at >= cutoff)
    )
    failed_24h = await session.scalar(
        select(func.count())
        .select_from(JobStatEvent)
        .where(JobStatEvent.status == JobStatus.FAILED.value, JobStatEvent.counted_at >= cutoff)
    )
    since = await session.scalar(select(func.min(JobStatEvent.counted_at)))
    audio_seconds = float(aggregate.audio_seconds or 0.0)
    inference_seconds = float(aggregate.inference_seconds or 0.0)
    rtf_count = int(aggregate.rtf_count or 0)
    rtf_sum = float(aggregate.rtf_sum or 0.0)
    return HistoricalStats(
        total_jobs=int(aggregate.total_jobs or 0),
        completed_jobs=int(aggregate.completed_jobs or 0),
        failed_jobs=int(aggregate.failed_jobs or 0),
        cancelled_jobs=int(aggregate.cancelled_jobs or 0),
        audio_seconds=audio_seconds,
        inference_seconds=inference_seconds,
        average_rtf=(rtf_sum / rtf_count) if rtf_count else None,
        weighted_rtf=(inference_seconds / audio_seconds) if audio_seconds > 0 else None,
        completed_last_24h=int(completed_24h or 0),
        failed_last_24h=int(failed_24h or 0),
        since=_utc_opt(since) if isinstance(since, datetime) else None,
        as_of=_utc_opt(aggregate.updated_at),
    )


async def _ensure_capacity(session: AsyncSession, settings: Settings) -> None:
    count = await session.scalar(
        select(func.count())
        .select_from(Job)
        .where(Job.status.in_([s.value for s in ACTIVE_STATUSES]))
    )
    if int(count or 0) >= settings.max_pending_jobs:
        raise APIError(429, "queue_full", "the job queue is full; retry later")


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _utc_opt(value: datetime | None) -> datetime | None:
    return _utc(value) if value is not None else None


def _job_out(job: Job) -> JobOut:
    integrity: dict[str, Any] | None = None
    if job.integrity_json:
        try:
            parsed = json.loads(job.integrity_json)
            integrity = parsed if isinstance(parsed, dict) else None
        except ValueError:
            integrity = None
    return JobOut(
        id=job.id,
        status=job.status,
        engine=job.engine_id,
        model=job.model_id,
        language=job.language,
        transcript_mode=job.transcript_mode,
        word_timestamps=job.word_timestamps,
        progress=job.progress,
        priority=job.priority,
        source=job.source,
        batch_id=job.batch_id,
        integrity=integrity,
        engine_version=job.engine_version,
        device=job.device,
        language_detected=job.language_detected,
        word_resolution_ms=job.word_resolution_ms,
        error_code=job.error_code,
        error_message=job.error_message,
        audio_duration_s=job.audio_duration_s,
        rtf=job.rtf,
        result_expired=job.result_expired,
        created_at=_utc(job.created_at),
        queued_at=_utc(job.queued_at),
        started_at=_utc_opt(job.started_at),
        finished_at=_utc_opt(job.finished_at),
    )


def _resident_settings(registry: EngineRegistry, *, editable: bool) -> ResidentSettingsOut | None:
    resident = registry.resident
    if resident is None:
        return None
    timeout = resident.idle_timeout
    override = timeout.override
    return ResidentSettingsOut(
        idle_timeout_s=override or timeout.default,
        default_idle_timeout_s=timeout.default,
        overridden=override is not None,
        max_workers=resident.capabilities.max_concurrency,
        loaded_workers=resident.loaded_workers,
        editable=editable,
    )


def _resolve_engine(
    registry: EngineRegistry,
    engine_id: str | None,
    model: str | None,
    language: str | None,
) -> tuple[Any, str]:
    try:
        engine = registry.get(engine_id)
    except EngineNotFound as exc:
        raise APIError(422, "engine_unavailable", str(exc), "engine") from exc
    caps = engine.capabilities
    resolved = model or caps.models[0]
    if resolved not in caps.models:
        raise APIError(
            422,
            "unsupported_model",
            f"model '{resolved}' is not available on engine '{caps.id}'",
            "model",
        )
    if language is not None and language not in caps.languages:
        raise UnsupportedLanguageError(f"language '{language}' is not supported", param="language")
    return engine, resolved


async def _create_job(
    *,
    request: Request,
    file: UploadFile,
    session: AsyncSession,
    settings: Settings,
    registry: EngineRegistry,
    engine_id: str | None,
    model: str | None,
    language: str | None,
    transcript_mode: str,
    word_timestamps: bool,
    priority: int = 0,
) -> tuple[Job, Path]:
    engine, resolved_model = _resolve_engine(registry, engine_id, model, language)
    if transcript_mode not in engine.capabilities.transcript_modes:
        raise APIError(
            422,
            "unsupported_transcript_mode",
            f"transcript mode '{transcript_mode}' is not supported",
            "transcript_mode",
        )
    if word_timestamps and not engine.capabilities.word_timestamps:
        raise APIError(
            422,
            "unsupported_timestamp_granularity",
            "word timestamps are not supported by this engine",
            "timestamp_granularities",
        )

    job_id = uuid.uuid4().hex
    content_length = request.headers.get("content-length")
    parsed_length: int | None = None
    if content_length:
        try:
            parsed_length = int(content_length)
        except ValueError as exc:
            raise APIError(400, "invalid_content_length", "invalid Content-Length") from exc
    try:
        stored: StoredUpload = await store_upload(
            file,
            asset_id=job_id,
            settings=settings,
            content_length=parsed_length,
        )
    except PayloadTooLarge as exc:
        raise APIError(413, exc.code, exc.message) from exc

    audio = AudioAsset(
        id=job_id,
        sha256=stored.sha256,
        path=str(stored.path),
        display_name=stored.display_name,
        mime=stored.mime,
        size_bytes=stored.size_bytes,
        duration_s=stored.duration_s,
        sample_rate=stored.sample_rate,
        channels=stored.channels,
        expires_at=_expires(settings.retention_audio_s),
    )
    job = Job(
        id=job_id,
        audio_id=job_id,
        status=JobStatus.QUEUED.value,
        engine_id=engine.id,
        model_id=resolved_model,
        language=language,
        transcript_mode=transcript_mode,
        word_timestamps=word_timestamps,
        priority=priority,
    )
    session.add(audio)
    session.add(job)
    return job, stored.path


def _validate_openai_params(
    *,
    engine_id: str,
    prompt: str | None,
    hotwords: str | None,
    temperature: float,
    stream: bool,
    response_format: str,
    granularities: list[str],
    supports_words: bool,
) -> None:
    if prompt and prompt.strip():
        raise APIError(
            422,
            "unsupported_parameter",
            f"engine '{engine_id}' does not support prompts",
            "prompt",
        )
    if hotwords and hotwords.strip():
        raise APIError(
            422,
            "unsupported_parameter",
            f"engine '{engine_id}' does not support hotwords",
            "hotwords",
        )
    if not math.isfinite(temperature) or temperature != 0:
        raise APIError(
            422,
            "unsupported_parameter",
            f"engine '{engine_id}' only supports greedy decoding (temperature=0)",
            "temperature",
        )
    if stream:
        raise APIError(
            422,
            "unsupported_parameter",
            "native streaming is not available for this model",
            "stream",
        )
    if response_format == "diarized_json":
        raise APIError(
            422,
            "unsupported_response_format",
            "speaker diarization is not available",
            "response_format",
        )
    if response_format not in {"json", "text", "verbose_json", "srt", "vtt"}:
        raise APIError(
            422,
            "unsupported_response_format",
            f"response format '{response_format}' is not supported",
            "response_format",
        )
    if granularities and granularities != ["word"]:
        raise APIError(
            422,
            "unsupported_timestamp_granularity",
            "only timestamp_granularities[]=word is supported",
            "timestamp_granularities",
        )
    if granularities == ["word"] and (response_format != "verbose_json" or not supports_words):
        raise APIError(
            422,
            "unsupported_timestamp_granularity",
            "word timestamps require verbose_json and an engine that supports them",
            "timestamp_granularities",
        )


async def _resolve_template(session: AsyncSession, name: str | None) -> TemplateDefinition | None:
    if name is None:
        return None
    payload = BUILTIN_TEMPLATES.get(name)
    if payload is not None:
        return TemplateDefinition.validate_definition(payload)
    row = await session.scalar(select(ExportTemplate).where(ExportTemplate.name == name))
    if row is None:
        raise APIError(404, "template_not_found", f"template '{name}' not found")
    try:
        return TemplateDefinition.validate_definition(json.loads(row.definition_json))
    except ValueError as exc:
        raise APIError(422, "template_invalid", "the stored template is invalid") from exc


def _select_result(
    result: TranscriptionResult,
    start: float | None,
    end: float | None,
    indices: str | None,
) -> TranscriptionResult:
    selected = result.segments
    if indices:
        try:
            wanted = {int(part) for part in indices.split(",") if part.strip()}
        except ValueError as exc:
            raise APIError(
                422, "invalid_selection", "indices must be a comma list of integers"
            ) from exc
        selected = [segment for segment in selected if segment.index in wanted]
    if start is not None:
        selected = [segment for segment in selected if segment.end > start]
    if end is not None:
        selected = [segment for segment in selected if segment.start < end]
    return TranscriptionResult(
        text=" ".join(segment.text for segment in selected).strip(),
        language_requested=result.language_requested,
        duration_s=result.duration_s,
        segments=selected,
        engine=result.engine,
        word_timestamps=result.word_timestamps,
        language_detected=result.language_detected,
        warnings=result.warnings,
        schema_version=result.schema_version,
    )


def _with_speaker_prefix(
    result: TranscriptionResult, speaker_by_segment: dict[int, str]
) -> TranscriptionResult:
    segments = [
        Segment(
            index=segment.index,
            start=segment.start,
            end=segment.end,
            text=(
                f"[{speaker_by_segment[segment.index]}] {segment.text}"
                if speaker_by_segment.get(segment.index)
                else segment.text
            ),
            words=segment.words,
            edited=segment.edited,
            original=segment.original,
        )
        for segment in result.segments
    ]
    return TranscriptionResult(
        text=" ".join(segment.text for segment in segments).strip(),
        language_requested=result.language_requested,
        duration_s=result.duration_s,
        segments=segments,
        engine=result.engine,
        word_timestamps=result.word_timestamps,
        language_detected=result.language_detected,
        warnings=result.warnings,
        schema_version=result.schema_version,
    )


async def _build_export_context(
    session: AsyncSession, job: Job, result: TranscriptionResult
) -> ExportContext:
    diarization = await _diarization_payload(session, job.id)
    speaker_by_segment: dict[int, str] = {}
    if diarization:
        turns = [
            SpeakerTurn(
                start=float(turn["start"]),
                end=float(turn["end"]),
                speaker=str(turn["speaker"]),
            )
            for turn in diarization.get("turns", [])
        ]
        speaker_by_segment = {
            index: speaker
            for index, speaker in assign_speakers(
                [(segment.index, segment.start, segment.end) for segment in result.segments],
                turns,
            ).items()
            if speaker
        }
    analyses = await _analysis_payloads(session, job.id)
    integrity = None
    if job.integrity_json:
        try:
            parsed = json.loads(job.integrity_json)
            integrity = parsed if isinstance(parsed, dict) else None
        except ValueError:
            integrity = None
    complete = True
    if integrity is not None:
        complete = bool(integrity.get("complete", True))
    return ExportContext(
        job_id=job.id,
        source=job.source,
        engine=job.engine_id,
        model=job.model_id,
        device=job.device,
        language=job.language_detected or job.language,
        duration_s=job.audio_duration_s,
        created_at=job.created_at.isoformat() if job.created_at else None,
        finished_at=job.finished_at.isoformat() if job.finished_at else None,
        complete=complete,
        integrity=integrity,
        segments=result.segments,
        speaker_by_segment=speaker_by_segment,
        diarization=diarization,
        analyses=analyses,
    )


async def _diarization_payload(session: AsyncSession, job_id: str) -> dict[str, Any] | None:
    row = await session.scalar(
        select(AnalysisJob)
        .where(
            AnalysisJob.job_id == job_id,
            AnalysisJob.kind == "diarization",
            AnalysisJob.status == "succeeded",
        )
        .order_by(AnalysisJob.finished_at.desc())
        .limit(1)
    )
    if row is None:
        return None
    artifact = await session.scalar(
        select(Artifact)
        .where(Artifact.job_id == job_id, Artifact.kind == "diarization")
        .order_by(Artifact.created_at.desc())
        .limit(1)
    )
    if artifact is None:
        return None
    try:
        with open(artifact.path, encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


async def _analysis_payloads(session: AsyncSession, job_id: str) -> list[dict[str, Any]]:
    rows = await session.scalars(
        select(AnalysisJob)
        .where(AnalysisJob.job_id == job_id, AnalysisJob.status == "succeeded")
        .order_by(AnalysisJob.finished_at)
    )
    payloads: list[dict[str, Any]] = []
    for row in rows:
        if not row.result_json:
            continue
        try:
            payload = json.loads(row.result_json)
        except ValueError:
            continue
        if not isinstance(payload, dict):
            continue
        payloads.append(
            {
                "id": row.id,
                "kind": row.kind,
                "profile": row.profile,
                "result": payload.get("result"),
                "provenance": payload.get("provenance"),
                "warnings": payload.get("warnings") or [],
            }
        )
    return payloads


async def _build_result(session: AsyncSession, job: Job) -> TranscriptionResult:
    rows = await session.scalars(
        select(DbSegment).where(DbSegment.job_id == job.id).order_by(DbSegment.idx)
    )
    segments: list[Segment] = []
    for row in rows:
        words_rows = await session.scalars(
            select(DbWord)
            .where(DbWord.job_id == job.id, DbWord.segment_idx == row.idx)
            .order_by(DbWord.idx)
        )
        segments.append(
            Segment(
                index=row.idx,
                start=row.start_s,
                end=row.end_s,
                text=row.text_edited if row.text_edited is not None else row.text_raw,
                words=[Word(w.text, w.start_s, w.end_s) for w in words_rows],
                edited=row.text_edited,
                original=row.text_raw if row.text_edited is not None else None,
            )
        )
    audio = await session.get(AudioAsset, job.audio_id) if job.audio_id else None
    return TranscriptionResult(
        text=" ".join(segment.text for segment in segments).strip(),
        language_requested=job.language or "auto",
        language_detected=job.language_detected,
        duration_s=job.audio_duration_s or (audio.duration_s if audio else 0.0),
        segments=segments,
        engine=EngineInfo(
            job.engine_id,
            job.engine_version or "unknown",
            job.model_id,
            job.device or "unknown",
        ),
        word_timestamps=WordTimestampsInfo(job.word_timestamps, job.word_resolution_ms, "engine"),
        warnings=json.loads(job.warnings_json or "[]"),
    )


async def _result_out(session: AsyncSession, job: Job) -> ResultOut:
    result = await _build_result(session, job)
    return ResultOut(
        job_id=job.id,
        text=result.text,
        language=result.language_requested,
        language_detected=result.language_detected,
        duration_s=result.duration_s,
        segments=[
            SegmentOut(
                index=segment.index,
                start=segment.start,
                end=segment.end,
                text=segment.text,
                edited=segment.edited,
                original=segment.original,
                words=[WordOut(text=w.text, start=w.start, end=w.end) for w in segment.words],
            )
            for segment in result.segments
        ],
        word_timestamps=result.word_timestamps.to_dict(),
        engine=result.engine.to_dict(),
        warnings=result.warnings,
    )


def _format_openai(
    result: TranscriptionResult, response_format: str, include_words: bool
) -> Response:
    if response_format == "text":
        return PlainTextResponse(result.text)
    if response_format == "srt":
        return Response(to_srt(result), media_type="application/x-subrip; charset=utf-8")
    if response_format == "vtt":
        return Response(to_vtt(result), media_type="text/vtt; charset=utf-8")
    if response_format == "verbose_json":
        payload: dict[str, Any] = {
            "task": "transcribe",
            "language": result.language_requested,
            "duration": result.duration_s,
            "text": result.text,
            "segments": [
                {
                    "id": segment.index,
                    "start": segment.start,
                    "end": segment.end,
                    "text": segment.text,
                    "words": [
                        {"word": word.text, "start": word.start, "end": word.end}
                        for word in segment.words
                    ]
                    if include_words
                    else [],
                }
                for segment in result.segments
            ],
            "warnings": result.warnings,
        }
        return JSONResponse(payload)
    return JSONResponse({"text": result.text})


def _unlink(path: str) -> bool:
    if not path:
        return True
    try:
        Path(path).unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _expires(seconds: int) -> datetime:
    # TTL=0 means "expire now"; active work is protected by the sweeper.
    return datetime.fromtimestamp(datetime.now(UTC).timestamp() + max(0, seconds), tz=UTC)
