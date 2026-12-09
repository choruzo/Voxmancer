"""Persistent job queue and asynchronous worker."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from voxmancer.audio.extract import extract_pcm
from voxmancer.audio.probe import sha256_file
from voxmancer.engines.registry import EngineRegistry
from voxmancer.jobs.state import (
    ACTIVE_STATUSES,
    InvalidTransition,
    JobStatus,
    assert_transition,
)
from voxmancer.metrics import (
    ACTIVE_JOBS,
    AUDIO_SECONDS_TOTAL,
    INFERENCE_ERRORS,
    INFERENCE_SECONDS,
    JOB_DURATION,
    JOBS_TOTAL,
    QUEUE_DEPTH,
    RTF,
)
from voxmancer.models import TranscriptionRequest, VoxmancerError
from voxmancer.models_db import Artifact, AudioAsset, Job, JobEvent, Segment, Word
from voxmancer.settings import Settings
from voxmancer.transcripts.validate import validate_result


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
        self.queue: asyncio.Queue[str] = asyncio.Queue()
        self._workers: list[asyncio.Task[None]] = []
        self._stopping = False
        self._running_ids: set[str] = set()

    async def start(self) -> None:
        await self._recover_interrupted()
        async with self.sessionmaker() as session:
            rows = await session.scalars(
                select(Job.id).where(
                    Job.status == JobStatus.QUEUED,
                    Job.cancel_requested.is_(False),
                )
            )
            for job_id in rows:
                await self.queue.put(job_id)
        QUEUE_DEPTH.set(self.queue.qsize())
        for index in range(self.settings.max_concurrent_jobs):
            self._workers.append(asyncio.create_task(self._worker(index), name=f"worker-{index}"))

    async def stop(self) -> None:
        self._stopping = True
        for worker in self._workers:
            worker.cancel()
        await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers.clear()

    async def enqueue(self, job_id: str) -> None:
        await self.queue.put(job_id)
        QUEUE_DEPTH.set(self.queue.qsize())

    async def process_now(self, job_id: str) -> None:
        """Run a queued job synchronously (OpenAI-compatible endpoint)."""
        await self._process(job_id)

    async def cancel(self, job_id: str) -> JobStatus:
        async with self.sessionmaker() as session:
            job = await session.get(Job, job_id)
            if job is None:
                raise LookupError(job_id)
            current = JobStatus(job.status)
            if current in {JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED}:
                raise InvalidTransition(current, JobStatus.CANCELLING)

            job.cancel_requested = True
            if current is JobStatus.QUEUED:
                await self._transition(session, job, JobStatus.CANCELLING, event="cancel_requested")
                await self._transition(session, job, JobStatus.CANCELLED, event="cancelled")
            else:
                await self._transition(session, job, JobStatus.CANCELLING, event="cancel_requested")
            await session.commit()
            return JobStatus(job.status)

    # -- worker -------------------------------------------------------

    async def _worker(self, index: int) -> None:
        while not self._stopping:
            job_id = await self.queue.get()
            QUEUE_DEPTH.set(self.queue.qsize())
            self._running_ids.add(job_id)
            try:
                await self._process(job_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # defensive: never kill the worker silently
                await self._fail(job_id, "worker_error", str(exc))
            finally:
                self._running_ids.discard(job_id)
                self.queue.task_done()
                ACTIVE_JOBS.set(len(self._running_ids))

    async def _process(self, job_id: str) -> None:
        async with self.sessionmaker() as session:
            job = await session.get(Job, job_id)
            if job is None or JobStatus(job.status) is not JobStatus.QUEUED:
                return
            if job.cancel_requested:
                await self._transition(session, job, JobStatus.CANCELLING, event="cancel_requested")
                await self._transition(session, job, JobStatus.CANCELLED, event="cancelled")
                await session.commit()
                return

            audio = await session.get(AudioAsset, job.audio_id)
            if audio is None:
                await self._fail_in_session(session, job, "audio_missing", "audio asset not found")
                return

            await self._transition(session, job, JobStatus.PREPROCESSING, event="preprocessing")
            started_wall = time.perf_counter()
            work_path = self.settings.work_dir / f"{job.id}.wav"
            try:
                await asyncio.to_thread(extract_pcm, Path(audio.path), work_path)
                artifact = Artifact(
                    job_id=job.id,
                    kind="normalized_wav",
                    path=str(work_path),
                    size_bytes=work_path.stat().st_size,
                    sha256=await asyncio.to_thread(sha256_file, work_path),
                    expires_at=_expires(self.settings.retention_artifact_s),
                )
                session.add(artifact)
                await session.commit()
            except Exception as exc:
                work_path.unlink(missing_ok=True)
                await self._fail_in_session(session, job, _error_code(exc), str(exc), finish=True)
                return

            await self._transition(session, job, JobStatus.RUNNING, event="running")
            job.started_at = datetime.now(UTC)
            await session.commit()

            engine = self.registry.get(job.engine_id)
            request = TranscriptionRequest(
                audio_path=work_path,
                model=job.model_id,
                language=job.language,
                transcript_mode=job.transcript_mode,
                word_timestamps=job.word_timestamps,
            )

            engine_started = time.perf_counter()
            try:
                result = await asyncio.wait_for(
                    asyncio.to_thread(engine.transcribe, request),
                    timeout=self.settings.inference_timeout_s,
                )
            except TimeoutError:
                INFERENCE_ERRORS.labels(engine=engine.id, code="engine_timeout").inc()
                await self._fail_in_session(
                    session,
                    job,
                    "engine_timeout",
                    "inference exceeded the configured timeout",
                    finish=True,
                )
                return
            except Exception as exc:
                INFERENCE_ERRORS.labels(engine=engine.id, code=_error_code(exc)).inc()
                work_path.unlink(missing_ok=True)
                await self._fail_in_session(session, job, _error_code(exc), str(exc), finish=True)
                return
            engine_elapsed = time.perf_counter() - engine_started

            await session.refresh(job)
            if job.cancel_requested or JobStatus(job.status) is JobStatus.CANCELLING:
                work_path.unlink(missing_ok=True)
                await self._transition(session, job, JobStatus.CANCELLED, event="cancelled")
                await session.commit()
                return

            await self._transition(session, job, JobStatus.POSTPROCESSING, event="postprocessing")
            try:
                validate_result(result)
                await self._persist_result(session, job, result)
            except Exception as exc:
                work_path.unlink(missing_ok=True)
                await self._fail_in_session(session, job, _error_code(exc), str(exc), finish=True)
                return

            job.progress = 100
            job.audio_duration_s = result.duration_s
            job.rtf = engine_elapsed / result.duration_s if result.duration_s else None
            job.finished_at = datetime.now(UTC)
            await self._transition(session, job, JobStatus.COMPLETED, event="completed")
            await session.commit()

            total = time.perf_counter() - started_wall
            JOB_DURATION.labels(
                engine=engine.id, model=job.model_id, status=JobStatus.COMPLETED
            ).observe(total)
            if job.rtf is not None:
                RTF.labels(engine=engine.id, model=job.model_id).observe(job.rtf)
            INFERENCE_SECONDS.labels(engine=engine.id, model=job.model_id).observe(engine_elapsed)
            AUDIO_SECONDS_TOTAL.labels(engine=engine.id, model=job.model_id).inc(result.duration_s)

    # -- persistence helpers -----------------------------------------

    async def _persist_result(self, session: AsyncSession, job: Job, result: Any) -> None:
        await session.execute(delete(Word).where(Word.job_id == job.id))
        await session.execute(delete(Segment).where(Segment.job_id == job.id))
        for segment in result.segments:
            session.add(
                Segment(
                    job_id=job.id,
                    idx=segment.index,
                    start_s=segment.start,
                    end_s=segment.end,
                    text_raw=segment.text,
                )
            )
            for idx, word in enumerate(segment.words):
                session.add(
                    Word(
                        job_id=job.id,
                        segment_idx=segment.index,
                        idx=idx,
                        start_s=word.start,
                        end_s=word.end,
                        text=word.text,
                    )
                )
        job.result_expired = False

    async def _transition(
        self,
        session: AsyncSession,
        job: Job,
        target: JobStatus,
        *,
        event: str,
    ) -> None:
        current = JobStatus(job.status)
        assert_transition(current, target)
        job.status = target.value
        seq = await session.scalar(
            select(func.coalesce(func.max(JobEvent.seq), 0)).where(JobEvent.job_id == job.id)
        )
        session.add(
            JobEvent(
                job_id=job.id,
                seq=int(seq or 0) + 1,
                type=event,
                payload_json=json.dumps({"status": target.value}),
            )
        )
        JOBS_TOTAL.labels(status=target.value, engine=job.engine_id, model=job.model_id).inc()
        ACTIVE_JOBS.set(len(self._running_ids))

    async def _fail(self, job_id: str, code: str, message: str) -> None:
        async with self.sessionmaker() as session:
            job = await session.get(Job, job_id)
            if job is not None:
                await self._fail_in_session(session, job, code, message, finish=True)

    async def _fail_in_session(
        self,
        session: AsyncSession,
        job: Job,
        code: str,
        message: str,
        *,
        finish: bool = False,
    ) -> None:
        current = JobStatus(job.status)
        job.error_code = code
        job.error_message = message[:2000]
        if finish:
            job.finished_at = datetime.now(UTC)
        if current not in {JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED}:
            try:
                await self._transition(session, job, JobStatus.FAILED, event="failed")
            except InvalidTransition:
                job.status = JobStatus.FAILED.value
        await session.commit()

    async def _recover_interrupted(self) -> None:
        async with self.sessionmaker() as session:
            rows = await session.scalars(
                select(Job).where(Job.status.in_([s.value for s in ACTIVE_STATUSES]))
            )
            for job in rows:
                status = JobStatus(job.status)
                if status is JobStatus.QUEUED:
                    continue
                if status is JobStatus.CANCELLING:
                    job.status = JobStatus.CANCELLED.value
                    job.error_code = "worker_restart"
                    job.error_message = "worker restarted while cancelling"
                    job.finished_at = datetime.now(UTC)
                    session.add(
                        JobEvent(
                            job_id=job.id,
                            seq=1,
                            type="recovered_cancelled",
                            payload_json="{}",
                        )
                    )
                else:
                    job.status = JobStatus.FAILED.value
                    job.error_code = "worker_restart"
                    job.error_message = "worker restarted while the job was active"
                    job.finished_at = datetime.now(UTC)
                    session.add(
                        JobEvent(
                            job_id=job.id,
                            seq=1,
                            type="recovered_failed",
                            payload_json="{}",
                        )
                    )
            await session.commit()


def _expires(seconds: int) -> datetime | None:
    if seconds <= 0:
        return None
    return datetime.fromtimestamp(time.time() + seconds, tz=UTC)


def _error_code(exc: Exception) -> str:
    if isinstance(exc, VoxmancerError):
        return exc.code
    return "engine_error"
