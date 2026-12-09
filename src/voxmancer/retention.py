"""Retention sweeper and startup cleanup (ADR 0007).

TTL semantics: ``0`` means "expire immediately". Negative values are rejected by
settings validation. Active jobs are always exempt. A file is only forgotten
after the filesystem removal succeeds (or the file is already gone), so a
failed unlink is retried on the next sweep.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from voxmancer.jobs.state import ACTIVE_STATUSES, JobStatus
from voxmancer.models_db import Artifact, AudioAsset, Job, Segment, Word
from voxmancer.settings import Settings

log = logging.getLogger(__name__)


async def sweep(sessionmaker: async_sessionmaker[AsyncSession], settings: Settings) -> None:
    now = datetime.now(UTC)
    async with sessionmaker() as session:
        active_jobs = set(
            await session.scalars(
                select(Job.id).where(Job.status.in_([s.value for s in ACTIVE_STATUSES]))
            )
        )
        active_audio = set(
            await session.scalars(
                select(Job.audio_id).where(Job.status.in_([s.value for s in ACTIVE_STATUSES]))
            )
        )
        expired_audio = await session.scalars(
            select(AudioAsset).where(
                AudioAsset.expires_at.is_not(None),
                AudioAsset.expires_at <= now,
                AudioAsset.path != "",
            )
        )
        for asset in expired_audio:
            if asset.id in active_audio:
                continue
            if _unlink(asset.path):
                asset.path = ""

        expired_artifacts = await session.scalars(
            select(Artifact).where(
                Artifact.expires_at.is_not(None),
                Artifact.expires_at <= now,
            )
        )
        for artifact in expired_artifacts:
            if artifact.job_id in active_jobs:
                continue
            if _unlink(artifact.path):
                await session.delete(artifact)

        cutoff = now - timedelta(seconds=max(0, settings.retention_transcript_s))
        expired_jobs = await session.scalars(
            select(Job).where(
                Job.status == JobStatus.COMPLETED,
                Job.result_expired.is_(False),
                Job.finished_at.is_not(None),
                Job.finished_at <= cutoff,
            )
        )
        for job in expired_jobs:
            await session.execute(delete(Word).where(Word.job_id == job.id))
            await session.execute(delete(Segment).where(Segment.job_id == job.id))
            job.result_expired = True

        await session.commit()


async def cleanup_orphans(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    """Remove temp files and work files that have no artifact row."""
    for path in settings.tmp_dir.glob("*"):
        if path.is_file():
            _unlink(str(path))
    async with sessionmaker() as session:
        known = set(
            await session.scalars(select(Artifact.path).where(Artifact.kind == "normalized_wav"))
        )
    for path in settings.work_dir.glob("*.wav"):
        if str(path) not in known:
            _unlink(str(path))


async def run_sweeper(sessionmaker: async_sessionmaker[AsyncSession], settings: Settings) -> None:
    await cleanup_orphans(sessionmaker, settings)
    while True:
        try:
            await sweep(sessionmaker, settings)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("retention sweep failed")
        await asyncio.sleep(max(30, settings.retention_sweep_s))


def _unlink(path: str) -> bool:
    if not path:
        return True
    try:
        Path(path).unlink(missing_ok=True)
        return True
    except OSError:
        log.warning("could not remove expired file; will retry")
        return False
