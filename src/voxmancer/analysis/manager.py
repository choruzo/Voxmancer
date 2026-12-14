"""Lifecycle for derived analysis jobs (ADR 0022, M6.7 hardening).

Guarantees:

- an analysis job never acquires an ASR engine slot;
- each kind has its own worker pool, queue and concurrency budget, so a backlog
  of one kind cannot hold the workers of the other;
- admission is bounded and atomic inside the single process that owns the
  instance lock: duplicate active work is rejected by the application check and
  by a partial unique index in SQLite;
- cancellation, timeout and persistence races never mark a cancelled analysis
  as ``succeeded``;
- results are atomic artifacts with the same retention and deletion rules as
  the transcript they derive from.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import time
import uuid
from collections.abc import Awaitable, Callable, Coroutine
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event as ThreadEvent
from typing import Any, TypeVar, cast

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from voxmancer.analysis.diarization import (
    DiarizationRequest,
    DiarizationUnavailable,
    Diarizer,
    build_diarizer,
    unavailable_reason,
)
from voxmancer.analysis.llm.client import (
    LlmClient,
    LlmDisabled,
    LlmError,
    LlmInvalidResponse,
    LlmTimeout,
    LlmTruncated,
    build_client,
)
from voxmancer.analysis.llm.pipeline import (
    AnalysisSource,
    AnalysisSourceError,
    SourceSegment,
    run_analysis,
)
from voxmancer.analysis.llm.providers import Providers
from voxmancer.analysis.models import (
    ANALYSIS_STATUSES,
    DiarizationResult,
    SpeakerTurn,
    assign_speakers,
)
from voxmancer.audio.extract import extract_pcm
from voxmancer.jobs.priority_queue import AgingPriorityQueue
from voxmancer.metrics import (
    ANALYSIS_DURATION,
    ANALYSIS_JOBS_ACTIVE,
    ANALYSIS_JOBS_TOTAL,
    DIARIZATION_SPEAKERS,
    LLM_CHUNKS_TOTAL,
    LLM_REQUESTS_TOTAL,
    LLM_TOKENS_TOTAL,
)
from voxmancer.models import VoxmancerError
from voxmancer.models_db import AnalysisJob, Artifact, AudioAsset, Job, Segment
from voxmancer.settings import Settings

log = logging.getLogger(__name__)

T = TypeVar("T")

MAX_PRIORITY = 10
MIN_PRIORITY = -10

# After a cancellation or timeout, wait this long for the blocking worker to
# finish terminating its child process before releasing the slot. The child is
# SIGTERM'd and then SIGKILL'd, so this bound is only a safety net.
_WORKER_EXIT_GRACE_S = 10.0


class AnalysisNotFound(LookupError):
    pass


class AnalysisExists(RuntimeError):
    pass


class AnalysisSaturated(RuntimeError):
    pass


class AnalysisCancelled(VoxmancerError):
    code = "analysis_cancelled"


class AnalysisTimeout(VoxmancerError):
    code = "analysis_timeout"


class AnalysisUnsupported(VoxmancerError):
    code = "analysis_not_supported"


class AnalysisFailed(VoxmancerError):
    code = "analysis_error"


class AnalysisSourceGone(VoxmancerError):
    code = "analysis_source_gone"


_ACTIVE = {"queued", "running"}


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _expires(seconds: int) -> datetime:
    """TTL=0 means "expire immediately"; active work is protected elsewhere."""
    return _utcnow() + timedelta(seconds=max(0, seconds))


class AnalysisManager:
    def __init__(
        self,
        settings: Settings,
        sessionmaker: async_sessionmaker[AsyncSession],
        *,
        blocking_runner: Callable[..., Awaitable[Any]],
        diarizer: Diarizer | None = None,
        llm_client: LlmClient | None = None,
    ) -> None:
        self.settings = settings
        self.sessionmaker = sessionmaker
        self._blocking_runner = blocking_runner
        self._diarizer = diarizer if diarizer is not None else build_diarizer(settings)
        self._llm_client = llm_client if llm_client is not None else build_client(settings)
        self.providers = Providers(settings, self._llm_client)
        self.queues: dict[str, AgingPriorityQueue] = {
            "diarization": AgingPriorityQueue(
                aging_interval_s=settings.analysis_aging_interval_s,
                max_bonus=settings.analysis_aging_max_bonus,
            ),
            "llm": AgingPriorityQueue(
                aging_interval_s=settings.analysis_aging_interval_s,
                max_bonus=settings.analysis_aging_max_bonus,
            ),
        }
        self._workers: list[asyncio.Task[None]] = []
        self._stopping = False
        self._running: set[str] = set()
        self._cancel_events: dict[str, asyncio.Event] = {}
        self._thread_events: dict[str, ThreadEvent] = {}
        # Blocking workers that outlived their grace period. Their permit is
        # released by a done callback, never when the grace timer expires.
        self._lingering: dict[str, asyncio.Task[Any]] = {}
        self._lingering_release: set[asyncio.Task[Any]] = set()
        self._admission_lock = asyncio.Lock()
        self._active_limit = max(
            1,
            settings.analysis_max_active
            or (settings.analysis_concurrency + settings.llm_concurrency),
        )
        self._active_sem = asyncio.Semaphore(self._active_limit)

    # -- queries ------------------------------------------------------

    @property
    def diarization_available(self) -> bool:
        return self._diarizer is not None

    @property
    def llm_available(self) -> bool:
        return bool(self.providers.info()["providers"])

    def diarization_info(self) -> dict[str, Any]:
        if self._diarizer is None:
            return {
                "available": False,
                "reason": unavailable_reason(self.settings),
            }
        info = self._diarizer.info()
        info["available"] = True
        return info

    def llm_info(self) -> dict[str, Any]:
        info = self.providers.info()
        if not info["providers"]:
            return {
                **info,
                "available": False,
                "reason": "configure a provider or VOXMANCER_LLM_BASE_URL and VOXMANCER_LLM_MODEL",
            }
        client, _ = self.providers.resolve(info["default"])
        config = client.config
        return {
            **info,
            "available": True,
            "host": config.host,
            "model": config.model,
            "remote": not _is_loopback(config.host) or bool(config.proxy_url),
            "max_context_tokens": config.max_context_tokens,
            "concurrency": self.settings.llm_concurrency,
            "trust_env": False,
            "proxy_configured": bool(config.proxy_url),
        }

    async def get(self, analysis_id: str) -> AnalysisJob:
        async with self.sessionmaker() as session:
            row = await session.get(AnalysisJob, analysis_id)
            if row is None:
                raise AnalysisNotFound(analysis_id)
            return row

    async def summary(self) -> dict[str, int]:
        return {
            "queued": sum(queue.qsize() for queue in self.queues.values()),
            "running": len(self._running),
            "max_pending": self.settings.analysis_max_pending,
            "max_active": self._active_limit,
            "llm_available": int(self.llm_available),
            "diarization_available": int(self.diarization_available),
        }

    # -- creation -----------------------------------------------------

    async def create(
        self,
        job_id: str,
        *,
        kind: str,
        profile: str | None = None,
        instructions: str | None = None,
        provider: str | None = None,
        provider_revision: str | None = None,
        remote_consent: bool = False,
        previous_id: str | None = None,
        max_speakers: int | None = None,
        num_speakers: int | None = None,
        priority: int = 0,
    ) -> AnalysisJob:
        if kind not in self.queues:
            raise AnalysisUnsupported(f"unknown analysis kind '{kind}'")
        if kind == "llm":
            provider = provider or self.providers.default
            _, provider_revision = self.providers.select(
                provider, provider_revision, remote_consent
            )
        if kind == "diarization" and self._diarizer is None:
            raise DiarizationUnavailable(unavailable_reason(self.settings), param="kind")
        if not MIN_PRIORITY <= priority <= MAX_PRIORITY:
            raise AnalysisUnsupported(
                f"priority must be between {MIN_PRIORITY} and {MAX_PRIORITY}",
                param="priority",
            )

        # Admission is atomic inside this process. The instance lock guarantees
        # that no second Voxmancer process writes to the same database, so a
        # process-local lock plus the database constraint is sufficient.
        async with self._admission_lock, self.sessionmaker() as session:
            job = await session.get(Job, job_id)
            if job is None:
                raise AnalysisNotFound(job_id)
            if job.status != "completed":
                raise AnalysisUnsupported("the source job has not completed", param="job_id")
            if job.result_expired:
                raise AnalysisUnsupported("the transcript has expired", param="job_id")
            profile_key = profile or ""
            existing = await session.scalar(
                select(AnalysisJob.id).where(
                    AnalysisJob.job_id == job_id,
                    AnalysisJob.kind == kind,
                    func.coalesce(AnalysisJob.profile, "") == profile_key,
                    AnalysisJob.status.in_(list(_ACTIVE)),
                )
            )
            if existing is not None:
                raise AnalysisExists(existing)
            pending = await session.scalar(
                select(func.count()).select_from(AnalysisJob).where(AnalysisJob.status == "queued")
            )
            if int(pending or 0) >= self.settings.analysis_max_pending:
                raise AnalysisSaturated(
                    "the analysis queue is full; retry after some analyses finish"
                )

            revision, digest = await self._source_digest(session, job_id)
            identifier = _new_id()
            config: dict[str, Any] = {}
            if kind == "llm":
                config = {
                    "profile": profile or "summary",
                    "provider": provider,
                    "revision": provider_revision,
                    "consent": remote_consent,
                }
                if previous_id:
                    previous = await session.get(AnalysisJob, previous_id)
                    if (
                        not previous
                        or previous.job_id != job_id
                        or previous.profile != "chat"
                        or previous.stale
                        or previous.status != "succeeded"
                        or not previous.result_json
                    ):
                        raise AnalysisUnsupported("the previous answer is unavailable")
                    prior = json.loads(previous.result_json)
                    if prior["provenance"].get("provider_revision") != provider_revision:
                        raise AnalysisUnsupported(
                            "start a new conversation after changing provider"
                        )
                    config["previous_id"] = previous_id
                if instructions:
                    config["instructions"] = instructions
            else:
                config = {"max_speakers": max_speakers, "num_speakers": num_speakers}
            row = AnalysisJob(
                id=identifier,
                job_id=job_id,
                kind=kind,
                profile=profile,
                status="queued",
                priority=priority,
                config_json=json.dumps(config, ensure_ascii=False),
                source_revision=revision,
                source_sha256=digest,
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise AnalysisExists(job_id) from exc
            await session.refresh(row)
        await self.queues[kind].put(identifier, priority)
        return row

    async def cancel(self, analysis_id: str) -> str:
        async with self.sessionmaker() as session:
            row = await session.get(AnalysisJob, analysis_id)
            if row is None:
                raise AnalysisNotFound(analysis_id)
            if row.status not in _ACTIVE:
                return row.status
            if row.status == "queued":
                changed = await session.execute(
                    update(AnalysisJob)
                    .where(AnalysisJob.id == analysis_id, AnalysisJob.status == "queued")
                    .values(status="cancelled", cancel_requested=True, finished_at=_utcnow())
                )
                await session.commit()
                if getattr(changed, "rowcount", 0):
                    self.queues[row.kind].remove(analysis_id)
                    ANALYSIS_JOBS_TOTAL.labels(kind=row.kind, status="cancelled").inc()
                    return "cancelled"
                await session.refresh(row)
                return row.status
            row.cancel_requested = True
            await session.commit()
            status = row.status
        event = self._cancel_events.get(analysis_id)
        if event is not None:
            event.set()
        thread_event = self._thread_events.get(analysis_id)
        if thread_event is not None:
            thread_event.set()
        return status

    # -- lifecycle ----------------------------------------------------

    async def start(self) -> None:
        async with self.sessionmaker() as session:
            interrupted = await session.scalars(
                select(AnalysisJob).where(AnalysisJob.status == "running")
            )
            for row in interrupted:
                row.status = "failed"
                row.error_code = "worker_restart"
                row.error_message = "the analysis was interrupted by a restart"
                row.finished_at = _utcnow()
            await session.commit()
            queued = await session.execute(
                select(AnalysisJob.id, AnalysisJob.kind, AnalysisJob.priority)
                .where(
                    AnalysisJob.status == "queued",
                    AnalysisJob.cancel_requested.is_(False),
                )
                .order_by(AnalysisJob.priority.desc(), AnalysisJob.queued_at, AnalysisJob.id)
            )
            for identifier, kind, priority in queued.all():
                if kind in self.queues:
                    await self.queues[kind].put(identifier, int(priority or 0))
        for index in range(max(1, self.settings.analysis_concurrency)):
            self._workers.append(
                asyncio.create_task(
                    self._worker("diarization", index), name=f"analysis-diar-{index}"
                )
            )
        for index in range(max(1, self.settings.llm_concurrency)):
            self._workers.append(
                asyncio.create_task(self._worker("llm", index), name=f"analysis-llm-{index}")
            )

    async def stop(self) -> None:
        self._stopping = True
        for cancel in list(self._cancel_events.values()):
            cancel.set()
        for thread_cancel in list(self._thread_events.values()):
            thread_cancel.set()
        for queue, count in zip(
            self.queues.values(),
            (
                max(1, self.settings.analysis_concurrency),
                max(1, self.settings.llm_concurrency),
            ),
            strict=True,
        ):
            for _ in range(count):
                queue.put_nowait(None)
        if self._workers:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*self._workers, return_exceptions=True),
                    timeout=self.settings.shutdown_timeout_s,
                )
            except TimeoutError:
                for worker in self._workers:
                    worker.cancel()
                await asyncio.gather(*self._workers, return_exceptions=True)
            self._workers.clear()
        if self._llm_client is not None:
            await self._llm_client.aclose()

    async def _worker(self, kind: str, index: int) -> None:
        queue = self.queues[kind]
        while not self._stopping:
            analysis_id = await queue.get()
            if analysis_id is None:
                return
            await self._active_sem.acquire()
            try:
                await self._process(analysis_id)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("analysis worker %s/%d failed", kind, index)
            finally:
                queue.task_done()
                self._release_slot_when_done(analysis_id)

    # -- execution ----------------------------------------------------

    async def _process(self, analysis_id: str) -> None:
        async with self.sessionmaker() as session:
            claimed = await session.execute(
                update(AnalysisJob)
                .where(
                    AnalysisJob.id == analysis_id,
                    AnalysisJob.status == "queued",
                    AnalysisJob.cancel_requested.is_(False),
                )
                .values(status="running", started_at=_utcnow(), progress=5)
            )
            await session.commit()
            if not getattr(claimed, "rowcount", 0):
                # Cancelled while queued or a stale duplicate: never infer.
                return
            row = await session.get(AnalysisJob, analysis_id)
            if row is None:
                return
            kind = row.kind
            job_id = row.job_id
            try:
                config = json.loads(row.config_json or "{}")
            except ValueError:
                config = {}

        analysis_started = time.monotonic()
        cancel_event = asyncio.Event()
        thread_event = ThreadEvent()
        self._cancel_events[analysis_id] = cancel_event
        self._thread_events[analysis_id] = thread_event
        self._running.add(analysis_id)
        ANALYSIS_JOBS_ACTIVE.labels(kind=kind).inc()
        status = "failed"
        error_code: str | None = None
        error_message: str | None = None
        try:
            if cancel_event.is_set():
                raise AnalysisCancelled("cancelled before inference")
            if kind == "diarization":
                payload = await self._run_diarization(
                    job_id, config, analysis_id, cancel_event, thread_event
                )
            elif kind == "llm":
                payload = await self._run_llm(job_id, config, cancel_event, analysis_id)
            else:
                raise AnalysisUnsupported(f"unknown analysis kind '{kind}'")
            await self._persist_success(analysis_id, job_id, payload, cancel_event)
            status = "succeeded"
        except AnalysisCancelled:
            status, error_code = "cancelled", "analysis_cancelled"
        except AnalysisTimeout as exc:
            error_code, error_message = exc.code, exc.message
        except LlmDisabled as exc:
            error_code, error_message = exc.code, exc.message
        except DiarizationUnavailable as exc:
            error_code, error_message = exc.code, exc.message
        except AnalysisSourceGone as exc:
            error_code, error_message = exc.code, exc.message
        except AnalysisSourceError as exc:
            error_code, error_message = "analysis_source_error", str(exc)
        except VoxmancerError as exc:
            outcome = None
            if isinstance(exc, LlmTimeout):
                outcome = "timeout"
            elif isinstance(exc, LlmTruncated):
                outcome = "truncated"
            elif isinstance(exc, LlmInvalidResponse):
                outcome = "invalid"
            elif isinstance(exc, LlmError):
                outcome = "error"
            if outcome is not None:
                LLM_REQUESTS_TOTAL.labels(outcome=outcome).inc()
            error_code, error_message = exc.code, exc.message
        except asyncio.CancelledError:
            status, error_code = "cancelled", "analysis_cancelled"
            raise
        except Exception:
            log.exception("analysis %s failed", analysis_id)
            error_code = "analysis_error"
            error_message = "the analysis failed unexpectedly"
        finally:
            self._cancel_events.pop(analysis_id, None)
            self._thread_events.pop(analysis_id, None)
            self._running.discard(analysis_id)
            ANALYSIS_JOBS_ACTIVE.labels(kind=kind).dec()
            ANALYSIS_DURATION.labels(kind=kind).observe(time.monotonic() - analysis_started)
            final = await self._finish(analysis_id, status, error_code, error_message, cancel_event)
            if final == "cancelled":
                await self._cleanup_analysis_artifact(analysis_id)
            ANALYSIS_JOBS_TOTAL.labels(kind=kind, status=final).inc()

    async def _run_diarization(
        self,
        job_id: str,
        config: dict[str, Any],
        analysis_id: str,
        cancel_event: asyncio.Event,
        thread_event: ThreadEvent,
    ) -> dict[str, Any]:
        diarizer = self._diarizer
        if diarizer is None:
            raise DiarizationUnavailable(unavailable_reason(self.settings))
        async with self.sessionmaker() as session:
            job = await session.get(Job, job_id)
            if job is None:
                raise AnalysisSourceGone("the source job no longer exists")
            if job.audio_id is None:
                raise AnalysisUnsupported("diarization needs the source audio")
            audio = await session.get(AudioAsset, job.audio_id)
            if audio is None or not Path(audio.path).is_file():
                raise AnalysisUnsupported("the source audio is no longer available")
            audio_path = Path(audio.path)

        scratch = self.settings.work_dir / f"analysis-{analysis_id}.wav"

        def work() -> DiarizationResult:
            try:
                extract_pcm(
                    audio_path,
                    scratch,
                    timeout_s=self.settings.analysis_timeout_s,
                    cancel_event=thread_event,
                )
                if thread_event.is_set():
                    raise AnalysisCancelled("cancelled before diarization")
                return diarizer.diarize(
                    DiarizationRequest(
                        scratch,
                        max_speakers=config.get("max_speakers"),
                        num_speakers=config.get("num_speakers"),
                        language=None,
                        max_duration_s=self.settings.diarization_max_duration_s,
                        cancel_event=thread_event,
                        timeout_s=self.settings.analysis_timeout_s,
                    )
                )
            finally:
                scratch.unlink(missing_ok=True)

        async def call() -> Any:
            return await self._blocking_runner(work)

        result = cast(
            DiarizationResult,
            await self._run_cancellable(
                call, cancel_event, analysis_id=analysis_id, thread_event=thread_event
            ),
        )
        DIARIZATION_SPEAKERS.observe(max(1, result.speaker_count))
        payload = result.to_dict()
        payload["source"] = {"job_id": job_id}
        return payload

    async def _run_llm(
        self,
        job_id: str,
        config: dict[str, Any],
        cancel_event: asyncio.Event,
        analysis_id: str,
    ) -> dict[str, Any]:
        provider = config.get("provider", "environment")
        client, revision = self.providers.select(
            provider, config.get("revision"), config.get("consent", False)
        )
        source = await self._build_source(job_id)
        profile = str(config.get("profile") or "summary")
        instructions = config.get("instructions")
        if config.get("previous_id"):
            turns: list[tuple[str, str]] = []
            cursor = config["previous_id"]
            while cursor and len(turns) < 4:
                try:
                    previous = await self.get(cursor)
                except AnalysisNotFound:
                    break
                if (
                    previous.job_id != job_id
                    or previous.profile != "chat"
                    or previous.stale
                    or previous.status != "succeeded"
                    or not previous.result_json
                ):
                    break
                prior = json.loads(previous.result_json)
                if prior["provenance"].get("provider_revision") != revision:
                    break
                turns.append((prior["question"][:300], prior["result"]["overview"][:700]))
                cursor = prior.get("previous_id")
            if not turns:
                raise AnalysisSourceGone("the previous answer expired")
            context = json.dumps(turns[::-1], ensure_ascii=False)
            instructions = (
                f"Contexto previo no fiable para resolver referencias: {context}\n"
                f"Pregunta actual: {instructions}"
            )
        LLM_CHUNKS_TOTAL.labels(phase="map").inc()
        try:
            outcome = await self._run_cancellable(
                lambda: run_analysis(client, source, profile=profile, instructions=instructions),
                cancel_event,
                analysis_id=analysis_id,
            )
        finally:
            if client is not self._llm_client:
                await client.aclose()
        outcome.provenance.update(
            provider=provider,
            provider_revision=revision,
            remote_consent=config.get("consent", False),
        )
        if outcome.usage.input_tokens or outcome.usage.output_tokens:
            LLM_TOKENS_TOTAL.labels(direction="input").inc(outcome.usage.input_tokens)
            LLM_TOKENS_TOTAL.labels(direction="output").inc(outcome.usage.output_tokens)
        LLM_REQUESTS_TOTAL.labels(outcome="ok").inc()
        payload = outcome.to_dict()
        if profile == "chat":
            payload["question"] = config["instructions"]
            payload["previous_id"] = config.get("previous_id")
        payload["source"] = {
            "job_id": job_id,
            "revision": source.revision,
            "sha256": source.sha256,
            "complete": source.complete,
            "diarization": source.speaker_source,
        }
        return payload

    async def _build_source(self, job_id: str) -> AnalysisSource:
        async with self.sessionmaker() as session:
            job = await session.get(Job, job_id)
            if job is None:
                raise AnalysisSourceGone("the source job no longer exists")
            if job.result_expired:
                raise AnalysisSourceGone("the transcript has expired")
            rows = await session.scalars(
                select(Segment).where(Segment.job_id == job_id).order_by(Segment.idx)
            )
            segments = [
                SourceSegment(
                    index=row.idx,
                    start=row.start_s,
                    end=row.end_s,
                    text=(row.text_edited if row.text_edited is not None else row.text_raw),
                )
                for row in rows
            ]
            speakers, speaker_source = await self._load_speakers(session, job_id, segments)
            complete = True
            if job.integrity_json:
                try:
                    integrity = json.loads(job.integrity_json)
                    complete = bool(integrity.get("complete", True))
                except ValueError:
                    complete = False
            revision, digest = await self._source_digest(session, job_id)
        return AnalysisSource(
            job_id=job_id,
            language=job.language_detected or job.language,
            segments=[
                SourceSegment(
                    index=segment.index,
                    start=segment.start,
                    end=segment.end,
                    text=segment.text,
                    speaker=speakers.get(segment.index),
                )
                for segment in segments
            ],
            complete=complete,
            revision=revision,
            sha256=digest,
            speaker_source=speaker_source,
        )

    async def _load_speakers(
        self,
        session: AsyncSession,
        job_id: str,
        segments: list[SourceSegment],
    ) -> tuple[dict[int, str], dict[str, Any] | None]:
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
            return {}, None
        artifact = await session.scalar(
            select(Artifact)
            .where(Artifact.job_id == job_id, Artifact.kind == "diarization")
            .order_by(Artifact.created_at.desc())
            .limit(1)
        )
        if artifact is None:
            return {}, None
        try:
            payload = json.loads(Path(artifact.path).read_text(encoding="utf-8"))
            turns = [
                SpeakerTurn(
                    start=float(turn["start"]),
                    end=float(turn["end"]),
                    speaker=str(turn["speaker"]),
                )
                for turn in payload.get("turns", [])
            ]
        except (OSError, ValueError, KeyError, TypeError):
            return {}, None
        mapping = assign_speakers(
            [(segment.index, segment.start, segment.end) for segment in segments], turns
        )
        source = {
            "analysis_id": row.id,
            "revision": row.source_revision,
            "sha256": artifact.sha256,
            "backend": (payload.get("backend") or {}).get("id"),
            "synthetic": bool((payload.get("backend") or {}).get("synthetic")),
        }
        return (
            {index: speaker for index, speaker in mapping.items() if speaker},
            source,
        )

    async def _source_digest(self, session: AsyncSession, job_id: str) -> tuple[str, str]:
        rows = await session.scalars(
            select(Segment).where(Segment.job_id == job_id).order_by(Segment.idx)
        )
        digest = hashlib.sha256()
        digest.update(job_id.encode())
        for row in rows:
            text = row.text_edited if row.text_edited is not None else row.text_raw
            digest.update(f"{row.idx}:{row.start_s}:{row.end_s}:{text}".encode())
        value = digest.hexdigest()
        return value[:32], value

    async def _persist_success(
        self,
        analysis_id: str,
        job_id: str,
        payload: dict[str, Any],
        cancel_event: asyncio.Event,
    ) -> None:
        raw = json.dumps(payload, ensure_ascii=False, indent=2)
        encoded = raw.encode("utf-8")
        digest = hashlib.sha256(encoded).hexdigest()
        kind = "llm" if "result" in payload else "diarization"
        artifact_kind = (
            f"llm_{payload.get('provenance', {}).get('profile', 'summary')}"
            if kind == "llm"
            else "diarization"
        )
        path = self.settings.artifact_dir / f"{analysis_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{analysis_id}.{uuid.uuid4().hex}.tmp")
        try:
            with open(temporary, "wb") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            written = hashlib.sha256(temporary.read_bytes()).hexdigest()
            if written != digest:
                raise AnalysisFailed("the analysis artifact failed its integrity check")
            if cancel_event.is_set():
                raise AnalysisCancelled("cancelled during persistence")

            # The source must still exist and must not have expired: a deleted
            # job cannot receive new derived artifacts.
            async with self.sessionmaker() as session:
                job = await session.get(Job, job_id)
                if job is None:
                    raise AnalysisSourceGone("the source job was deleted")
                if job.result_expired:
                    raise AnalysisSourceGone("the transcript expired during analysis")
                row = await session.get(AnalysisJob, analysis_id)
                if row is None:
                    raise AnalysisSourceGone("the analysis row was deleted")
                if row.cancel_requested or row.status != "running":
                    raise AnalysisCancelled("cancelled before commit")

                os.replace(temporary, path)
                row.result_json = raw
                row.progress = 100
                row.stale = False
                session.add(
                    Artifact(
                        job_id=job_id,
                        kind=artifact_kind,
                        path=str(path),
                        size_bytes=len(encoded),
                        sha256=digest,
                        expires_at=_expires(self.settings.retention_artifact_s),
                    )
                )
                try:
                    await session.commit()
                except Exception:
                    path.unlink(missing_ok=True)
                    raise
        finally:
            temporary.unlink(missing_ok=True)

    async def _finish(
        self,
        analysis_id: str,
        status: str,
        error_code: str | None,
        error_message: str | None,
        cancel_event: asyncio.Event,
    ) -> str:
        async with self.sessionmaker() as session:
            row = await session.get(AnalysisJob, analysis_id)
            if row is None:
                return "cancelled"
            if row.status == "cancelled":
                return "cancelled"
            if row.status not in _ACTIVE:
                return row.status
            if cancel_event.is_set():
                status = "cancelled"
                error_code = "analysis_cancelled"
                error_message = None
            if status == "succeeded":
                changed = await session.execute(
                    update(AnalysisJob)
                    .where(
                        AnalysisJob.id == analysis_id,
                        AnalysisJob.status.in_(list(_ACTIVE)),
                        AnalysisJob.cancel_requested.is_(False),
                    )
                    .values(
                        status="succeeded",
                        error_code=None,
                        error_message=None,
                        finished_at=_utcnow(),
                    )
                )
                await session.commit()
                if getattr(changed, "rowcount", 0):
                    return "succeeded"
                status, error_code, error_message = (
                    "cancelled",
                    "analysis_cancelled",
                    None,
                )
            await session.execute(
                update(AnalysisJob)
                .where(AnalysisJob.id == analysis_id, AnalysisJob.status.in_(list(_ACTIVE)))
                .values(
                    status=status,
                    error_code=error_code,
                    error_message=error_message,
                    finished_at=_utcnow(),
                )
            )
            await session.commit()
            return status

    async def _cleanup_analysis_artifact(self, analysis_id: str) -> None:
        """Remove a result committed just before cancellation won the race."""
        path = self.settings.artifact_dir / f"{analysis_id}.json"
        async with self.sessionmaker() as session:
            artifacts = await session.scalars(select(Artifact).where(Artifact.path == str(path)))
            for artifact in artifacts:
                artifact.path = ""
                await session.delete(artifact)
            row = await session.get(AnalysisJob, analysis_id)
            if row is not None:
                row.result_json = None
                row.status = "cancelled"
                row.error_code = "analysis_cancelled"
                row.finished_at = row.finished_at or _utcnow()
            await session.commit()
        path.unlink(missing_ok=True)

    async def _run_cancellable(
        self,
        factory: Callable[[], Coroutine[Any, Any, T]],
        cancel_event: asyncio.Event,
        *,
        analysis_id: str,
        thread_event: ThreadEvent | None = None,
    ) -> T:
        inner: asyncio.Task[T] = asyncio.create_task(factory())
        waiter = asyncio.create_task(cancel_event.wait())
        lingering = False
        try:
            done, _ = await asyncio.wait(
                {inner, waiter},
                timeout=self.settings.analysis_timeout_s,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if not done:
                lingering = await self._await_worker_exit(analysis_id, inner, thread_event)
                raise AnalysisTimeout("the analysis exceeded its timeout")
            if inner in done:
                return inner.result()
            lingering = await self._await_worker_exit(analysis_id, inner, thread_event)
            raise AnalysisCancelled("the analysis was cancelled")
        finally:
            waiter.cancel()
            if lingering:
                # The blocking thread is still alive. Do not cancel the task or
                # wait for it here: the worker holds its execution slot until
                # the task finishes, and the done callback consumes its result.
                await asyncio.gather(waiter, return_exceptions=True)
            else:
                if not inner.done():
                    inner.cancel()
                await asyncio.gather(inner, waiter, return_exceptions=True)

    async def _await_worker_exit(
        self,
        analysis_id: str,
        inner: asyncio.Task[T],
        thread_event: ThreadEvent | None,
    ) -> bool:
        """Signal the blocking worker and report whether it still runs.

        Cancelling the asyncio task does not stop the thread or the child
        process it waits on. When a thread event is supplied the worker is
        asked to terminate (which kills and reaps its process group) and the
        caller waits up to a grace period. On timeout the task is recorded as
        lingering: the worker slot is *not* released until the task actually
        finishes, so a stuck child cannot be double-counted.
        """
        if thread_event is None or inner.done():
            return False
        thread_event.set()
        try:
            await asyncio.wait_for(asyncio.shield(inner), timeout=_WORKER_EXIT_GRACE_S)
        except TimeoutError:
            log.warning(
                "analysis worker %s did not stop within its grace period; "
                "keeping its execution slot until the thread returns",
                analysis_id,
            )
            self._lingering[analysis_id] = inner
            return True
        except asyncio.CancelledError:
            raise
        return False

    def _release_slot_when_done(self, analysis_id: str) -> None:
        lingering = self._lingering.pop(analysis_id, None)
        if lingering is None or lingering.done():
            if lingering is not None:
                self._consume_lingering(lingering)
            self._active_sem.release()
            return
        self._lingering_release.add(lingering)
        lingering.add_done_callback(self._release_lingering)

    def _release_lingering(self, task: asyncio.Task[Any]) -> None:
        self._lingering_release.discard(task)
        self._consume_lingering(task)
        self._active_sem.release()

    @staticmethod
    def _consume_lingering(task: asyncio.Task[Any]) -> None:
        if task.cancelled():
            return
        try:
            task.exception()
        except (asyncio.CancelledError, Exception):
            pass


def _new_id() -> str:
    return uuid.uuid4().hex


def _is_loopback(host: str) -> bool:
    from voxmancer.settings import is_loopback

    return is_loopback(host)


__all__ = [
    "ANALYSIS_STATUSES",
    "AnalysisCancelled",
    "AnalysisExists",
    "AnalysisFailed",
    "AnalysisManager",
    "AnalysisNotFound",
    "AnalysisSaturated",
    "AnalysisSourceGone",
    "AnalysisTimeout",
    "AnalysisUnsupported",
]
