"""Batches and priority metadata (M6.3, ADR 0023).

A batch is a grouping over existing jobs. It never changes a job's contract; it
copies its priority and exposes aggregate counters. The scheduler itself lives in
``voxmancer.jobs`` and orders by priority then FIFO.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from voxmancer.metrics import BATCHES_TOTAL
from voxmancer.models_db import Batch, Job

PRIORITY_MIN = -10
PRIORITY_MAX = 10
_ACTIVE = {"preprocessing", "running", "postprocessing", "cancelling"}
_TERMINAL = {"completed", "failed", "cancelled"}


class BatchError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def validate_priority(value: int) -> int:
    if not PRIORITY_MIN <= value <= PRIORITY_MAX:
        raise BatchError(
            "invalid_priority",
            f"priority must be between {PRIORITY_MIN} and {PRIORITY_MAX}",
        )
    return value


async def create_batch(
    session: AsyncSession,
    *,
    job_ids: list[str],
    name: str | None,
    priority: int,
    max_jobs: int,
) -> Batch:
    validate_priority(priority)
    unique_ids = list(dict.fromkeys(job_ids))
    if not unique_ids:
        raise BatchError("batch_empty", "a batch needs at least one job")
    if len(unique_ids) > max_jobs:
        raise BatchError("batch_limit", f"a batch may contain at most {max_jobs} jobs")

    rows = await session.scalars(select(Job).where(Job.id.in_(unique_ids)))
    jobs = {job.id: job for job in rows}
    missing = [job_id for job_id in unique_ids if job_id not in jobs]
    if missing:
        raise BatchError("batch_invalid_job", f"unknown job '{missing[0]}'")
    for job in jobs.values():
        if job.status not in {"queued", "preprocessing", "running", "postprocessing"}:
            raise BatchError("batch_invalid_job", f"job '{job.id}' is not active")
        if job.cancel_requested:
            raise BatchError("batch_invalid_job", f"job '{job.id}' is being cancelled")
        if job.batch_id is not None:
            raise BatchError("batch_invalid_job", f"job '{job.id}' already belongs to a batch")

    batch = Batch(
        id=uuid.uuid4().hex,
        name=name,
        status="queued",
        priority=priority,
        total_jobs=len(unique_ids),
        queued_jobs=len(unique_ids),
    )
    session.add(batch)
    for job in jobs.values():
        job.batch_id = batch.id
        job.priority = priority
    await session.commit()
    await session.refresh(batch)
    return batch


async def sync_batch(session: AsyncSession, batch_id: str) -> Batch:
    batch = await session.get(Batch, batch_id)
    if batch is None:
        raise BatchError("batch_not_found", "batch not found")
    rows = await session.execute(select(Job.status).where(Job.batch_id == batch_id))
    statuses = [row[0] for row in rows.all()]
    counts = {
        "queued": statuses.count("queued"),
        "running": sum(1 for value in statuses if value in _ACTIVE),
        "completed": statuses.count("completed"),
        "failed": statuses.count("failed"),
        "cancelled": statuses.count("cancelled"),
    }
    previous = batch.status
    if not statuses:
        status = "cancelled"
    elif counts["running"] > 0:
        status = "running"
    elif counts["queued"] > 0:
        status = "queued"
    elif counts["failed"] > 0:
        status = "failed"
    elif counts["cancelled"] > 0:
        status = "cancelled"
    else:
        status = "completed"

    batch.status = status
    batch.queued_jobs = counts["queued"]
    batch.running_jobs = counts["running"]
    batch.completed_jobs = counts["completed"]
    batch.failed_jobs = counts["failed"]
    batch.cancelled_jobs = counts["cancelled"]
    batch.total_jobs = len(statuses) or batch.total_jobs
    if status in _TERMINAL and previous not in _TERMINAL:
        batch.finished_at = datetime.now(UTC)
        BATCHES_TOTAL.labels(status=status).inc()
    await session.commit()
    return batch


async def batch_job_ids(session: AsyncSession, batch_id: str) -> list[str]:
    rows = await session.scalars(select(Job.id).where(Job.batch_id == batch_id))
    return list(rows)


def batch_payload(batch: Batch) -> dict[str, Any]:
    return {
        "id": batch.id,
        "name": batch.name,
        "status": batch.status,
        "priority": batch.priority,
        "total_jobs": batch.total_jobs,
        "queued_jobs": batch.queued_jobs,
        "running_jobs": batch.running_jobs,
        "completed_jobs": batch.completed_jobs,
        "failed_jobs": batch.failed_jobs,
        "cancelled_jobs": batch.cancelled_jobs,
        "created_at": batch.created_at,
        "finished_at": batch.finished_at,
    }
