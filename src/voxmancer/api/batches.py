"""Batch endpoints (M6.3)."""

from __future__ import annotations

from datetime import datetime

from fastapi import Depends, FastAPI
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from voxmancer.api.deps import READ, WRITE, Principal, get_manager, get_session, get_settings
from voxmancer.api.errors import APIError
from voxmancer.batches import (
    BatchError,
    batch_job_ids,
    batch_payload,
    create_batch,
    sync_batch,
)
from voxmancer.jobs.manager import JobManager
from voxmancer.jobs.state import InvalidTransition
from voxmancer.models_db import Batch, Job
from voxmancer.settings import Settings


class BatchCreate(BaseModel):
    job_ids: list[str] = Field(min_length=1, max_length=500)
    name: str | None = Field(default=None, max_length=120)
    priority: int = Field(default=0, ge=-10, le=10)


class BatchOut(BaseModel):
    id: str
    name: str | None
    status: str
    priority: int
    total_jobs: int
    queued_jobs: int
    running_jobs: int
    completed_jobs: int
    failed_jobs: int
    cancelled_jobs: int
    created_at: datetime
    finished_at: datetime | None


def _to_out(batch: Batch) -> BatchOut:
    return BatchOut(**batch_payload(batch))


def register_batch_routes(app: FastAPI) -> None:
    @app.post("/api/v1/batches", status_code=201, response_model=BatchOut)
    async def create(
        payload: BatchCreate,
        session: AsyncSession = Depends(get_session),
        manager: JobManager = Depends(get_manager),
        settings: Settings = Depends(get_settings),
        _: Principal = Depends(WRITE),
    ) -> BatchOut:
        try:
            batch = await create_batch(
                session,
                job_ids=payload.job_ids,
                name=payload.name,
                priority=payload.priority,
                max_jobs=settings.batch_max_jobs,
            )
        except BatchError as exc:
            status = 404 if exc.code == "batch_not_found" else 422
            raise APIError(status, exc.code, exc.message) from exc
        # Re-enqueue only jobs still waiting so the new priority applies. Jobs
        # already running are reprioritized in the database but must not get a
        # second queue entry; the queue itself also deduplicates by id.
        waiting = await session.scalars(
            select(Job.id).where(Job.id.in_(payload.job_ids), Job.status == "queued")
        )
        for job_id in waiting:
            await manager.enqueue(job_id, payload.priority)
        return _to_out(batch)

    @app.get("/api/v1/batches", response_model=list[BatchOut])
    async def list_batches(
        limit: int = 50,
        offset: int = 0,
        session: AsyncSession = Depends(get_session),
        _: Principal = Depends(READ),
    ) -> list[BatchOut]:
        limit = max(1, min(limit, 200))
        rows = await session.scalars(
            select(Batch).order_by(Batch.created_at.desc()).offset(max(0, offset)).limit(limit)
        )
        return [_to_out(batch) for batch in rows]

    @app.get("/api/v1/batches/{batch_id}", response_model=BatchOut)
    async def get_batch(
        batch_id: str,
        session: AsyncSession = Depends(get_session),
        _: Principal = Depends(READ),
    ) -> BatchOut:
        try:
            batch = await sync_batch(session, batch_id)
        except BatchError as exc:
            raise APIError(404, exc.code, exc.message) from exc
        return _to_out(batch)

    @app.post("/api/v1/batches/{batch_id}/cancel", response_model=BatchOut)
    async def cancel_batch(
        batch_id: str,
        session: AsyncSession = Depends(get_session),
        manager: JobManager = Depends(get_manager),
        _: Principal = Depends(WRITE),
    ) -> BatchOut:
        batch = await session.get(Batch, batch_id)
        if batch is None:
            raise APIError(404, "batch_not_found", "batch not found")
        cancelled = 0
        for job_id in await batch_job_ids(session, batch_id):
            try:
                await manager.cancel(job_id)
                cancelled += 1
            except (InvalidTransition, LookupError):
                continue
        batch = await sync_batch(session, batch_id)
        return _to_out(batch)


__all__ = ["BatchCreate", "BatchOut", "register_batch_routes"]
