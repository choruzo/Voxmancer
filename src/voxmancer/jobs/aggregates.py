"""Persistent, all-time job aggregates (M3-R04).

Retention deletes jobs, transcripts and audio, so figures computed from the
``jobs`` table shrink over time. ``job_aggregates`` keeps only non-sensitive
counters and sums that survive deletion:

* one ``JobStatEvent`` marker per terminal job (primary key ``job_id``);
* one ``job_aggregates`` row (``id = 1``) with the running totals.

The marker is inserted in the same transaction as the counter update. A second
attempt for the same job hits the primary key and is ignored, so recording a
job, reconciling after a crash or replaying a reconciliation can never count a
job twice. No audio, text, path or identifier beyond the opaque job id is ever
stored.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from voxmancer.jobs.state import JobStatus
from voxmancer.models_db import Job, JobAggregate, JobStatEvent

log = logging.getLogger(__name__)

AGGREGATE_ID = 1
TERMINAL_STATUSES: tuple[str, ...] = (
    JobStatus.COMPLETED.value,
    JobStatus.FAILED.value,
    JobStatus.CANCELLED.value,
)
RECONCILE_BATCH = 200
MAX_RECONCILE_BATCHES = 25


def _empty_aggregate() -> JobAggregate:
    return JobAggregate(
        id=AGGREGATE_ID,
        total_jobs=0,
        completed_jobs=0,
        failed_jobs=0,
        cancelled_jobs=0,
        audio_seconds=0.0,
        inference_seconds=0.0,
        rtf_sum=0.0,
        rtf_count=0,
        updated_at=None,
    )


async def _aggregate_row(session: AsyncSession) -> JobAggregate:
    aggregate = await session.get(JobAggregate, AGGREGATE_ID)
    if aggregate is None:
        aggregate = _empty_aggregate()
        session.add(aggregate)
    return aggregate


async def record_terminal_job(session: AsyncSession, job_id: str) -> bool:
    """Count ``job_id`` once. Returns ``True`` when this call did the counting.

    The marker insert and the counters are committed together. A duplicate call
    (same job, restart, reconciliation replay) sees the primary-key conflict,
    changes nothing and returns ``False``.
    """
    job = await session.get(Job, job_id)
    if job is None or job.status not in TERMINAL_STATUSES:
        return False

    now = datetime.now(UTC)
    inserted = await session.execute(
        sqlite_insert(JobStatEvent)
        .values(job_id=job.id, status=job.status, counted_at=now)
        .on_conflict_do_nothing(index_elements=["job_id"])
    )
    if getattr(inserted, "rowcount", 0) != 1:
        await session.rollback()
        return False

    aggregate = await _aggregate_row(session)
    aggregate.total_jobs = (aggregate.total_jobs or 0) + 1
    if job.status == JobStatus.COMPLETED.value:
        aggregate.completed_jobs = (aggregate.completed_jobs or 0) + 1
        duration = job.audio_duration_s
        if duration is not None and duration > 0:
            aggregate.audio_seconds = (aggregate.audio_seconds or 0.0) + duration
            engine_seconds = _engine_seconds(job.rtf, duration)
            if engine_seconds is not None:
                aggregate.inference_seconds = (aggregate.inference_seconds or 0.0) + engine_seconds
        if job.rtf is not None:
            aggregate.rtf_sum = (aggregate.rtf_sum or 0.0) + job.rtf
            aggregate.rtf_count = (aggregate.rtf_count or 0) + 1
    elif job.status == JobStatus.FAILED.value:
        aggregate.failed_jobs = (aggregate.failed_jobs or 0) + 1
    else:
        aggregate.cancelled_jobs = (aggregate.cancelled_jobs or 0) + 1
    aggregate.updated_at = now
    await session.commit()
    return True


def _engine_seconds(rtf: float | None, duration: float) -> float | None:
    if rtf is None or rtf < 0 or duration <= 0:
        return None
    return rtf * duration


async def reconcile_job_aggregates(session: AsyncSession, *, limit: int = RECONCILE_BATCH) -> int:
    """Count terminal jobs that do not have a marker yet. Safe to replay."""
    missing = (
        select(Job.id)
        .where(
            Job.status.in_(TERMINAL_STATUSES),
            Job.id.not_in(select(JobStatEvent.job_id)),
        )
        .order_by(Job.finished_at, Job.id)
        .limit(limit)
    )
    job_ids = list(await session.scalars(missing))
    counted = 0
    for job_id in job_ids:
        if await record_terminal_job(session, job_id):
            counted += 1
    return counted


async def reconcile_all(session: AsyncSession) -> int:
    """Reconcile in bounded batches so startup and the sweeper stay responsive."""
    total = 0
    for _ in range(MAX_RECONCILE_BATCHES):
        counted = await reconcile_job_aggregates(session)
        total += counted
        if counted < RECONCILE_BATCH:
            break
    return total


async def aggregate_snapshot(session: AsyncSession) -> JobAggregate:
    """Return the current aggregate row, reading zeros when it does not exist yet."""
    aggregate = await session.get(JobAggregate, AGGREGATE_ID)
    if aggregate is None:
        return _empty_aggregate()
    return aggregate
