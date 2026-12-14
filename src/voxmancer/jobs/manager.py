"""Persistent job queue with an explicit scheduler.

Guarantees (single scheduler instance per data directory):
- a job is claimed at most once (conditional UPDATE queued -> preprocessing);
- state changes and their event are written in the same transaction;
- the per-engine semaphore is held until the engine process has exited;
- cancellation sets a token and never releases the slot before the engine returns.

SQLite serialises writers. The scheduler lock file prevents two processes from
sharing the same data directory; this is checked at startup.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event as ThreadEvent
from typing import Any, TypeVar, cast

from sqlalchemy import CursorResult, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from voxmancer.audio.extract import extract_pcm
from voxmancer.audio.probe import sha256_file
from voxmancer.engines.registry import EngineRegistry
from voxmancer.jobs.aggregates import record_terminal_job
from voxmancer.jobs.priority_queue import AgingPriorityQueue
from voxmancer.jobs.state import (
    ACTIVE_STATUSES,
    InvalidTransition,
    JobStatus,
)
from voxmancer.metrics import (
    ACTIVE_JOBS,
    INFERENCE_ERRORS,
    INFERENCE_IN_FLIGHT,
    JOB_DURATION,
    JOB_PHASE_SECONDS,
    JOB_TIMEOUTS,
    JOBS_CANCELLED,
    JOBS_TOTAL,
    QUEUE_DEPTH,
    QUEUE_WAIT,
    observe_inference_completion,
)
from voxmancer.models import (
    EngineCancelledError,
    EngineTimeoutError,
    TranscriptionRequest,
    VoxmancerError,
)
from voxmancer.models_db import Artifact, AudioAsset, Job, JobEvent, Segment, Word
from voxmancer.settings import Settings
from voxmancer.transcripts.validate import validate_result

log = logging.getLogger(__name__)

T = TypeVar("T")
_TERMINAL = {JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED}


class JobManager:
    def __init__(
        self,
        settings: Settings,
        sessionmaker: async_sessionmaker[AsyncSession],
        registry: EngineRegistry,
    ) -> None:
        self.settings = settings
        self.sessionmaker = sessionmaker
        self.registry = registry
        self.queue: AgingPriorityQueue = AgingPriorityQueue(
            aging_interval_s=settings.job_aging_interval_s,
            max_bonus=settings.job_aging_max_bonus,
        )
        self.admission_lock = asyncio.Lock()
        self._workers: list[asyncio.Task[None]] = []
        self._stopping = False
        self._running_ids: set[str] = set()
        self._waiting_ids: set[str] = set()
        self._cancellation_tokens: dict[str, ThreadEvent] = {}
        self._terminal_events: dict[str, asyncio.Event] = {}
        self._terminal_waiters: dict[str, int] = {}
        self._threads: set[threading.Thread] = set()
        self._threads_lock = threading.Lock()
        self._engine_limits = {
            caps.id: asyncio.Semaphore(max(1, caps.max_concurrency))
            for caps in registry.capabilities()
        }
        self._global_inference_limit = settings.inference_concurrency_limit
        self._inference_budget = asyncio.Semaphore(self._global_inference_limit)

    def inference_slot(self, engine_id: str) -> AbstractAsyncContextManager[None]:
        """Global plus per-engine budget for file jobs and live segments.

        Every engine call acquires the global semaphore first and the engine
        semaphore second, in that fixed order. That prevents deadlocks between
        mixed file/live load and guarantees the global M2 budget even when
        several engines are registered. The context manager is only released
        after the caller returns, and ``run_blocking`` waits for its thread on
        cancellation, so a slot is never freed while an engine is still alive.
        """
        semaphore = self._engine_limits.get(engine_id)
        if semaphore is None:
            raise LookupError(f"unknown engine '{engine_id}'")

        @asynccontextmanager
        async def _slot() -> AsyncIterator[None]:
            async with self._inference_budget:
                async with semaphore:
                    yield

        return _slot()

    def engine_slot(self, engine_id: str) -> AbstractAsyncContextManager[None]:
        """Backward-compatible alias for :meth:`inference_slot`."""
        return self.inference_slot(engine_id)

    async def run_blocking(self, fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
        """Public wrapper used by live sessions to track their engine threads."""
        return await self._run_blocking(fn, *args, **kwargs)

    @property
    def active_processes(self) -> int:
        """Number of blocking engine/extraction threads still running."""
        with self._threads_lock:
            return len(self._threads)

    def diagnostics(self) -> dict[str, int]:
        """Sizes of the long-lived maps the memory probe watches (M4-R11).

        Read under the event loop; the sets and dicts are only mutated there.
        """
        return {
            "queue_depth": int(self.queue.qsize()),
            "running_jobs": len(self._running_ids),
            "waiting_jobs": len(self._waiting_ids),
            "cancellation_tokens": len(self._cancellation_tokens),
            "terminal_events": len(self._terminal_events),
            "terminal_waiters": len(self._terminal_waiters),
            "blocking_threads": self.active_processes,
        }

    async def start(self) -> None:
        await self._recover_interrupted()
        async with self.sessionmaker() as session:
            rows = await session.execute(
                select(Job.id, Job.priority)
                .where(Job.status == JobStatus.QUEUED, Job.cancel_requested.is_(False))
                .order_by(Job.priority.desc(), Job.queued_at, Job.created_at, Job.id)
            )
            for job_id, priority in rows.all():
                await self.queue.put(job_id, int(priority or 0))
        QUEUE_DEPTH.set(self.queue.qsize())
        for index in range(self.settings.max_concurrent_jobs):
            self._workers.append(asyncio.create_task(self._worker(index), name=f"worker-{index}"))

    async def stop(self) -> None:
        self._stopping = True
        for token in list(self._cancellation_tokens.values()):
            token.set()

        # Wake idle workers; active ones finish their current job because the
        # cancellation token makes the engine/extractor return.
        for _ in self._workers:
            self.queue.put_nowait(None)

        loop = asyncio.get_running_loop()
        if self._workers:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*self._workers, return_exceptions=True),
                    timeout=self.settings.shutdown_timeout_s,
                )
            except TimeoutError:
                log.error(
                    "worker shutdown exceeded %.1f s; cancelling tasks",
                    self.settings.shutdown_timeout_s,
                )
                for worker in self._workers:
                    worker.cancel()
                await asyncio.gather(*self._workers, return_exceptions=True)
            self._workers.clear()

        # A cancelled asyncio task does not stop its thread. Wait for the
        # tracked engine/extraction threads so the instance lock is only
        # released once no child process is controlled by Voxmancer.
        deadline = loop.time() + self.settings.shutdown_timeout_s
        while self.active_processes and loop.time() < deadline:
            await asyncio.sleep(0.05)
        if self.active_processes:
            log.error(
                "shutdown timed out with %d blocking task(s) still running; "
                "the instance lock will not be released",
                self.active_processes,
            )

    async def enqueue(self, job_id: str, priority: int | None = None) -> None:
        if priority is None:
            async with self.sessionmaker() as session:
                value = await session.scalar(select(Job.priority).where(Job.id == job_id))
            priority = int(value or 0)
        await self.queue.put(job_id, priority)
        QUEUE_DEPTH.set(self.queue.qsize())

    async def cancel(self, job_id: str) -> JobStatus:
        for _ in range(5):
            async with self.sessionmaker() as session:
                job = await session.get(Job, job_id)
                if job is None:
                    raise LookupError(job_id)
                current = JobStatus(job.status)
                if current in _TERMINAL:
                    raise InvalidTransition(current, JobStatus.CANCELLING)

                token = self._cancellation_tokens.get(job_id)
                if token is not None:
                    token.set()

                if current is JobStatus.QUEUED:
                    await self._transition_cas(
                        session,
                        job_id,
                        {JobStatus.QUEUED},
                        JobStatus.CANCELLING,
                        event="cancel_requested",
                        values={"cancel_requested": True},
                    )
                    await self._transition_cas(
                        session,
                        job_id,
                        {JobStatus.CANCELLING},
                        JobStatus.CANCELLED,
                        event="cancelled",
                    )
                    self._set_terminal(job_id)
                    self.queue.remove(job_id)
                else:
                    ok = await self._transition_cas(
                        session,
                        job_id,
                        {current},
                        JobStatus.CANCELLING,
                        event="cancel_requested",
                        values={"cancel_requested": True},
                    )
                    if not ok:
                        # The worker advanced the state between the read and
                        # the CAS; retry against the new state.
                        continue
                await session.commit()
                refreshed = await session.get(Job, job_id)
                return JobStatus(refreshed.status) if refreshed else JobStatus.CANCELLED
        raise InvalidTransition(JobStatus.RUNNING, JobStatus.CANCELLING)

    async def wait_for_terminal(self, job_id: str, timeout_s: float) -> JobStatus | None:
        status = await self._read_status(job_id)
        if status in _TERMINAL:
            return status

        event = self._terminal_events.get(job_id)
        if event is None:
            event = asyncio.Event()
            self._terminal_events[job_id] = event
        self._terminal_waiters[job_id] = self._terminal_waiters.get(job_id, 0) + 1
        try:
            # Close the race with a completion that happened between the first
            # read and the registration above.
            status = await self._read_status(job_id)
            if status in _TERMINAL:
                self._set_terminal(job_id)
            elif not event.is_set():
                try:
                    await asyncio.wait_for(event.wait(), timeout=timeout_s)
                except TimeoutError:
                    pass
            return await self._read_status(job_id)
        finally:
            remaining = self._terminal_waiters.get(job_id, 1) - 1
            if remaining <= 0:
                self._terminal_waiters.pop(job_id, None)
                self._terminal_events.pop(job_id, None)
            else:
                self._terminal_waiters[job_id] = remaining

    async def _read_status(self, job_id: str) -> JobStatus | None:
        async with self.sessionmaker() as session:
            job = await session.get(Job, job_id)
            return JobStatus(job.status) if job else None

    # -- worker -------------------------------------------------------

    async def _worker(self, index: int) -> None:
        while not self._stopping:
            job_id = await self.queue.get()
            QUEUE_DEPTH.set(self.queue.qsize())
            if job_id is None:
                self.queue.task_done()
                return
            try:
                await self._process(job_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self._fail(job_id, "worker_error", str(exc))
            finally:
                self.queue.task_done()

    async def _process(self, job_id: str) -> None:
        async with self.sessionmaker() as session:
            job = await session.get(Job, job_id)
            if job is None:
                return
            if JobStatus(job.status) is not JobStatus.QUEUED:
                # Stale queue entry (job cancelled, claimed twice or re-enqueued
                # with a new priority): never acquire a slot for it.
                return
            engine_id = job.engine_id
            requested_at = job.queued_at

        if engine_id not in self._engine_limits:
            await self._fail(job_id, "engine_unavailable", "engine not registered")
            return

        # A worker dequeues a job before the global/per-engine budget lets it
        # run. Count that window in QUEUE_DEPTH so queue + engine-wait is visible.
        self._waiting_ids.add(job_id)
        QUEUE_DEPTH.set(self.queue.qsize() + len(self._waiting_ids))
        try:
            async with self.inference_slot(engine_id):
                self._waiting_ids.discard(job_id)
                QUEUE_DEPTH.set(self.queue.qsize() + len(self._waiting_ids))
                self._running_ids.add(job_id)
                ACTIVE_JOBS.set(len(self._running_ids))
                token = ThreadEvent()
                self._cancellation_tokens[job_id] = token
                try:
                    await self._run_job(job_id, engine_id, token, requested_at)
                finally:
                    self._cancellation_tokens.pop(job_id, None)
                    self._running_ids.discard(job_id)
                    ACTIVE_JOBS.set(len(self._running_ids))
                    self._set_terminal(job_id)
        finally:
            self._waiting_ids.discard(job_id)
            QUEUE_DEPTH.set(self.queue.qsize() + len(self._waiting_ids))

    async def _run_job(
        self,
        job_id: str,
        engine_id: str,
        token: ThreadEvent,
        requested_at: datetime,
    ) -> None:
        async with self.sessionmaker() as session:
            claimed = await self._transition_cas(
                session,
                job_id,
                {JobStatus.QUEUED},
                JobStatus.PREPROCESSING,
                event="preprocessing",
                values={
                    "started_at": datetime.now(UTC),
                    "progress": 5,
                },
            )
            if not claimed:
                return
            claim_perf = time.perf_counter()
            claimed_wall = datetime.now(UTC)
            job = await session.get(Job, job_id)
            if job is None:
                return
            queue_seconds = max(0.0, (claimed_wall - _as_utc(requested_at)).total_seconds())
            QUEUE_WAIT.labels(engine=engine_id).observe(queue_seconds)
            JOB_PHASE_SECONDS.labels(phase="queue", engine=engine_id, model=job.model_id).observe(
                queue_seconds
            )
            if job.cancel_requested:
                await self._cancel_claimed(session, job_id)
                return
            audio = await session.get(AudioAsset, job.audio_id) if job.audio_id else None
            if audio is None:
                await self._fail_in_session(
                    session, job_id, "audio_missing", "audio asset not found"
                )
                return
            work_path = self.settings.work_dir / f"{job.id}.wav"
            try:
                await self._run_blocking(
                    extract_pcm, Path(audio.path), work_path, cancel_event=token
                )
                artifact = Artifact(
                    job_id=job.id,
                    kind="normalized_wav",
                    path=str(work_path),
                    size_bytes=work_path.stat().st_size,
                    sha256=await self._run_blocking(sha256_file, work_path),
                    expires_at=_expires(
                        min(self.settings.retention_artifact_s, self.settings.retention_audio_s)
                    ),
                )
                session.add(artifact)
                await session.commit()
            except Exception as exc:
                await session.rollback()
                await self._discard_work_artifact(session, job_id, work_path)
                if token.is_set() or self._stopping:
                    await self._stop_or_cancel(session, job_id)
                else:
                    await self._fail_in_session(session, job_id, _error_code(exc), str(exc))
                return

            if token.is_set():
                await self._discard_work_artifact(session, job_id, work_path)
                await self._stop_or_cancel(session, job_id)
                return

            started = await self._transition_cas(
                session,
                job_id,
                {JobStatus.PREPROCESSING},
                JobStatus.RUNNING,
                event="running",
                values={"progress": 30},
            )
            if not started:
                await self._discard_work_artifact(session, job_id, work_path)
                await self._cancel_claimed(session, job_id)
                return
            await session.refresh(job)
            if job.cancel_requested:
                await self._discard_work_artifact(session, job_id, work_path)
                await self._stop_or_cancel(session, job_id)
                return

            engine = self.registry.get(engine_id)
            request = TranscriptionRequest(
                audio_path=work_path,
                normalized_pcm=True,
                model=job.model_id,
                language=job.language,
                transcript_mode=job.transcript_mode,
                word_timestamps=job.word_timestamps,
            )
            preprocess_seconds = max(0.0, time.perf_counter() - claim_perf)
            JOB_PHASE_SECONDS.labels(
                phase="preprocess", engine=engine_id, model=job.model_id
            ).observe(preprocess_seconds)

            # NOTE: for the CrispASR CLI the model weights load inside this call,
            # so phase="engine" includes model load. Splitting it here would be a
            # fabricated number; M4.5 investigates a persistent engine process.
            in_flight = INFERENCE_IN_FLIGHT.labels(engine=engine_id, model=job.model_id)
            in_flight.inc()
            engine_started = time.perf_counter()
            engine_elapsed = 0.0
            engine_end = engine_started
            try:
                try:
                    result = await self._run_blocking(
                        engine.transcribe_controlled,
                        request,
                        cancel_event=token,
                        timeout_s=self.settings.inference_timeout_s,
                    )
                except EngineCancelledError:
                    INFERENCE_ERRORS.labels(engine=engine_id, code="engine_cancelled").inc()
                    await self._discard_work_artifact(session, job_id, work_path)
                    await self._stop_or_cancel(session, job_id)
                    return
                except EngineTimeoutError as exc:
                    INFERENCE_ERRORS.labels(engine=engine_id, code="engine_timeout").inc()
                    await self._discard_work_artifact(session, job_id, work_path)
                    await self._fail_in_session(session, job_id, "engine_timeout", str(exc))
                    return
                except Exception as exc:
                    INFERENCE_ERRORS.labels(engine=engine_id, code=_error_code(exc)).inc()
                    await self._discard_work_artifact(session, job_id, work_path)
                    await self._fail_in_session(session, job_id, _error_code(exc), str(exc))
                    return
            finally:
                engine_end = time.perf_counter()
                engine_elapsed = engine_end - engine_started
                in_flight.dec()
                JOB_PHASE_SECONDS.labels(
                    phase="engine", engine=engine_id, model=job.model_id
                ).observe(engine_elapsed)

            await session.refresh(job)
            if token.is_set() or job.cancel_requested:
                await self._discard_work_artifact(session, job_id, work_path)
                await self._cancel_claimed(session, job_id)
                return

            post = await self._transition_cas(
                session,
                job_id,
                {JobStatus.RUNNING},
                JobStatus.POSTPROCESSING,
                event="postprocessing",
                values={"progress": 85},
            )
            if not post:
                await self._discard_work_artifact(session, job_id, work_path)
                await self._cancel_claimed(session, job_id)
                return
            try:
                validate_result(result)
                await self._persist_result(session, job_id, result)
            except Exception as exc:
                await self._discard_work_artifact(session, job_id, work_path)
                await self._fail_in_session(session, job_id, _error_code(exc), str(exc))
                return

            await session.refresh(job)
            if job.cancel_requested or JobStatus(job.status) is JobStatus.CANCELLING:
                await self._discard_work_artifact(session, job_id, work_path)
                await self._stop_or_cancel(session, job_id)
                return

            rtf = engine_elapsed / result.duration_s if result.duration_s else None
            completed = await self._transition_cas(
                session,
                job_id,
                {JobStatus.POSTPROCESSING},
                JobStatus.COMPLETED,
                event="completed",
                values={
                    "progress": 100,
                    "finished_at": datetime.now(UTC),
                    "audio_duration_s": result.duration_s,
                    "rtf": rtf,
                    "result_expired": False,
                    "engine_version": result.engine.version,
                    "device": result.engine.device,
                    "language_detected": result.language_detected,
                    "word_resolution_ms": result.word_timestamps.resolution_ms,
                    "warnings_json": json.dumps(result.warnings, ensure_ascii=False),
                },
            )
            if not completed:
                await self._cancel_claimed(session, job_id)
                return
            await session.commit()

            # End-to-end from job creation: queue, preprocessing, engine and
            # postprocessing. The per-phase histograms split this value.
            total = (datetime.now(UTC) - _as_utc(job.created_at)).total_seconds()
            JOB_DURATION.labels(
                engine=engine_id, model=job.model_id, status=JobStatus.COMPLETED
            ).observe(max(0.0, total))
            observe_inference_completion(
                engine=engine_id,
                model=job.model_id,
                audio_seconds=result.duration_s,
                inference_seconds=engine_elapsed,
            )
            postprocess_seconds = max(0.0, time.perf_counter() - engine_end)
            JOB_PHASE_SECONDS.labels(
                phase="postprocess", engine=engine_id, model=job.model_id
            ).observe(postprocess_seconds)

    async def _run_blocking(self, fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
        """Run ``fn`` in a tracked thread and await its result.

        Tracking the thread is what makes shutdown honest: cancelling the
        awaiting coroutine would otherwise leave an engine process running.
        """
        loop = asyncio.get_running_loop()
        future: asyncio.Future[T] = loop.create_future()

        def deliver(value: T | None = None, error: BaseException | None = None) -> None:
            if future.done():
                return
            if error is not None:
                future.set_exception(error)
            else:
                future.set_result(cast(T, value))

        def runner() -> None:
            try:
                value = fn(*args, **kwargs)
            except BaseException as exc:
                try:
                    loop.call_soon_threadsafe(deliver, None, exc)
                except RuntimeError:
                    pass
            else:
                try:
                    loop.call_soon_threadsafe(deliver, value, None)
                except RuntimeError:
                    pass
            finally:
                with self._threads_lock:
                    self._threads.discard(threading.current_thread())

        thread = threading.Thread(target=runner, daemon=True, name="voxmancer-worker")
        with self._threads_lock:
            self._threads.add(thread)
        thread.start()
        try:
            return await asyncio.shield(future)
        except asyncio.CancelledError:
            # A thread cannot be cancelled. Wait for it to actually return so
            # the caller does not release an engine slot or delete an input
            # while the engine is still reading it. The engine's own
            # cancel_event/timeout is what bounds this wait.
            while not future.done():
                try:
                    await asyncio.shield(future)
                except asyncio.CancelledError:
                    continue
                except BaseException:
                    break
            raise

    async def _stop_or_cancel(self, session: AsyncSession, job_id: str) -> None:
        if self._stopping:
            await self._fail_in_session(
                session, job_id, "worker_restart", "service stopped while the job was active"
            )
        else:
            await self._cancel_claimed(session, job_id)

    async def _discard_work_artifact(
        self, session: AsyncSession, job_id: str, work_path: Path
    ) -> None:
        """Remove the normalized WAV row before unlinking its file.

        Committing the artifact and then deleting the file on cancellation used
        to leave a dangling ``artifacts`` row, which a backup/restore integrity
        check correctly rejects. Deleting the row first keeps the database free
        of references to files that no longer exist.
        """
        artifact = await session.scalar(
            select(Artifact).where(Artifact.job_id == job_id, Artifact.kind == "normalized_wav")
        )
        if artifact is not None:
            await session.delete(artifact)
            await session.commit()
        work_path.unlink(missing_ok=True)

    async def _cancel_claimed(self, session: AsyncSession, job_id: str) -> None:
        current = await session.get(Job, job_id)
        if current is None:
            return
        await session.refresh(current)
        status = JobStatus(current.status)
        if status in {JobStatus.CANCELLED, JobStatus.COMPLETED, JobStatus.FAILED}:
            return
        if status is not JobStatus.CANCELLING:
            await self._transition_cas(
                session,
                job_id,
                {status},
                JobStatus.CANCELLING,
                event="cancel_requested",
                values={"cancel_requested": True},
            )
        await self._transition_cas(
            session,
            job_id,
            {JobStatus.CANCELLING},
            JobStatus.CANCELLED,
            event="cancelled",
            values={"finished_at": datetime.now(UTC)},
        )

    # -- transitions and events ---------------------------------------

    async def _transition_cas(
        self,
        session: AsyncSession,
        job_id: str,
        from_states: set[JobStatus],
        target: JobStatus,
        *,
        event: str,
        values: dict[str, Any] | None = None,
    ) -> bool:
        updates: dict[str, Any] = {"status": target.value}
        if values:
            updates.update(values)
        result = await session.execute(
            update(Job)
            .where(Job.id == job_id, Job.status.in_([s.value for s in from_states]))
            .values(**updates)
        )
        if not isinstance(result, CursorResult) or result.rowcount != 1:
            return False
        seq = (
            int(
                await session.scalar(
                    select(func.coalesce(func.max(JobEvent.seq), 0)).where(
                        JobEvent.job_id == job_id
                    )
                )
                or 0
            )
            + 1
        )
        session.add(
            JobEvent(
                job_id=job_id,
                seq=seq,
                type=event,
                payload_json=json.dumps({"status": target.value}, ensure_ascii=False),
            )
        )
        labels = await session.execute(select(Job.engine_id, Job.model_id).where(Job.id == job_id))
        engine_id, model_id = labels.one()
        await session.commit()
        JOBS_TOTAL.labels(status=target.value, engine=engine_id, model=model_id).inc()
        if target is JobStatus.CANCELLED:
            JOBS_CANCELLED.labels(engine=engine_id, model=model_id).inc()
        elif target is JobStatus.FAILED and values and values.get("error_code") == "engine_timeout":
            JOB_TIMEOUTS.labels(engine=engine_id, model=model_id).inc()
        if target in _TERMINAL:
            # Persist the all-time aggregate. The per-job marker makes this
            # safe to replay; a failure here must never undo the transition,
            # so the sweeper reconciles it later.
            try:
                await record_terminal_job(session, job_id)
            except Exception:
                await session.rollback()
                log.exception("could not update the historical aggregate; it will be reconciled")
        return True

    async def _persist_result(self, session: AsyncSession, job_id: str, result: Any) -> None:
        await session.execute(delete(Word).where(Word.job_id == job_id))
        await session.execute(delete(Segment).where(Segment.job_id == job_id))
        for segment in result.segments:
            session.add(
                Segment(
                    job_id=job_id,
                    idx=segment.index,
                    start_s=segment.start,
                    end_s=segment.end,
                    text_raw=segment.text,
                )
            )
            for idx, word in enumerate(segment.words):
                session.add(
                    Word(
                        job_id=job_id,
                        segment_idx=segment.index,
                        idx=idx,
                        start_s=word.start,
                        end_s=word.end,
                        text=word.text,
                    )
                )

    async def _fail(self, job_id: str, code: str, message: str) -> None:
        async with self.sessionmaker() as session:
            await self._fail_in_session(session, job_id, code, message)

    async def _fail_in_session(
        self, session: AsyncSession, job_id: str, code: str, message: str
    ) -> None:
        await session.rollback()
        job = await session.get(Job, job_id)
        if job is None:
            return
        status = JobStatus(job.status)
        if status in {JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED}:
            return
        if status is not JobStatus.CANCELLING:
            await self._transition_cas(
                session,
                job_id,
                {status},
                JobStatus.FAILED,
                event="failed",
                values={
                    "error_code": code,
                    "error_message": message[:2000],
                    "finished_at": datetime.now(UTC),
                },
            )
        else:
            await self._transition_cas(
                session,
                job_id,
                {JobStatus.CANCELLING},
                JobStatus.FAILED,
                event="failed",
                values={
                    "error_code": code,
                    "error_message": message[:2000],
                    "finished_at": datetime.now(UTC),
                },
            )

    async def _recover_interrupted(self) -> None:
        async with self.sessionmaker() as session:
            rows = await session.scalars(
                select(Job)
                .where(Job.status.in_([s.value for s in ACTIVE_STATUSES]))
                .order_by(Job.queued_at, Job.created_at, Job.id)
            )
            for job in rows:
                status = JobStatus(job.status)
                if status is JobStatus.QUEUED:
                    continue
                target = JobStatus.CANCELLED if status is JobStatus.CANCELLING else JobStatus.FAILED
                await self._transition_cas(
                    session,
                    job.id,
                    {status},
                    target,
                    event="recovered_cancelled"
                    if target is JobStatus.CANCELLED
                    else "recovered_failed",
                    values={
                        "error_code": "worker_restart",
                        "error_message": "worker restarted while the job was active",
                        "finished_at": datetime.now(UTC),
                    },
                )

    def _set_terminal(self, job_id: str) -> None:
        event = self._terminal_events.get(job_id)
        if event is None:
            return
        event.set()
        if self._terminal_waiters.get(job_id, 0) == 0:
            self._terminal_events.pop(job_id, None)


def _as_utc(value: datetime) -> datetime:
    """SQLite returns naive datetimes; treat a missing tzinfo as UTC."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _expires(seconds: int) -> datetime:
    # TTL=0 means "expire now"; active jobs are protected by the sweeper.
    return datetime.now(UTC) + timedelta(seconds=max(0, seconds))


def _error_code(exc: Exception) -> str:
    if isinstance(exc, VoxmancerError):
        return exc.code
    return "engine_error"
