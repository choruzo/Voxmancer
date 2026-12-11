"""Retention sweeper and startup cleanup (ADR 0007).

TTL semantics: ``0`` means "expire immediately". Negative values are rejected by
settings validation. Active jobs are always exempt. A file is only forgotten
after the filesystem removal succeeds (or the file is already gone), so a
failed unlink is retried on the next sweep.

``cleanup_orphans`` runs once at startup, before the API accepts requests. It
also removes audio files that have no persisted ``AudioAsset`` reference, which
covers a crash between writing the file and committing the row. During normal
operation the periodic sweep retries orphan audio deletion with a grace period
so an upload in flight is never mistaken for an orphan.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from voxmancer.api.audio_access import RECENT_ACCESS_GRACE_S, AudioLeaseRegistry
from voxmancer.jobs.aggregates import reconcile_all
from voxmancer.jobs.state import ACTIVE_STATUSES, JobStatus
from voxmancer.models_db import AnalysisJob, Artifact, AudioAsset, Job, Segment, Word
from voxmancer.settings import Settings

log = logging.getLogger(__name__)

ORPHAN_GRACE_S = 60.0


async def sweep(
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
    leases: AudioLeaseRegistry | None = None,
) -> None:
    now = datetime.now(UTC)
    active_lease_paths = leases.active_paths() if leases is not None else set()
    recent_cutoff = now - timedelta(seconds=RECENT_ACCESS_GRACE_S)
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
                # Never race a response that is still streaming this file.
                or_(
                    AudioAsset.last_accessed_at.is_(None),
                    AudioAsset.last_accessed_at < recent_cutoff,
                ),
            )
        )
        for asset in expired_audio:
            if asset.id in active_audio:
                continue
            if _resolved(asset.path) in active_lease_paths:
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
                if artifact.kind == "diarization" or artifact.kind.startswith("llm_"):
                    analysis_id = Path(artifact.path).stem
                    await session.execute(
                        update(AnalysisJob)
                        .where(AnalysisJob.id == analysis_id)
                        .values(result_json=None, progress=100)
                    )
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

    # Retry orphan audio deletion, but only for files old enough that a commit
    # in another request cannot still be pending.
    async with sessionmaker() as session:
        known_audio = set(
            await session.scalars(select(AudioAsset.path).where(AudioAsset.path != ""))
        )
    _cleanup_audio_dir(
        settings,
        known_audio,
        older_than=time.time() - max(ORPHAN_GRACE_S, float(settings.retention_sweep_s)),
    )

    # Count terminal jobs that were not recorded (crash between committing the
    # transition and updating the aggregate). Idempotent: a counted job is
    # skipped by its marker.
    async with sessionmaker() as session:
        try:
            await reconcile_all(session)
        except Exception:
            log.exception("historical aggregate reconciliation failed; will retry")


async def cleanup_orphans(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    """Remove temp files, work files without an artifact and unreferenced audio.

    Called during startup, before any upload can be accepted, so it can remove
    every unreferenced file without a grace period.
    """
    for path in settings.tmp_dir.glob("*"):
        if path.is_file():
            _unlink(str(path))
    async with sessionmaker() as session:
        known_work = set(
            await session.scalars(select(Artifact.path).where(Artifact.kind == "normalized_wav"))
        )
        known_audio = set(
            await session.scalars(select(AudioAsset.path).where(AudioAsset.path != ""))
        )
    for path in settings.work_dir.glob("*.wav"):
        if str(path) not in known_work:
            _unlink(str(path))
    # Live segment WAVs are never persisted; anything left at startup belongs
    # to a session that did not clean up.
    live_dir = settings.work_dir / "live"
    if live_dir.is_dir():
        for path in live_dir.glob("*.wav"):
            _unlink(str(path))
    _cleanup_audio_dir(settings, known_audio, older_than=None)


def _cleanup_audio_dir(
    settings: Settings,
    known_paths: set[str],
    *,
    older_than: float | None,
) -> None:
    known = {_resolved(path) for path in known_paths if path}
    for path in settings.audio_dir.glob("*.bin"):
        if _resolved(str(path)) in known:
            continue
        if older_than is not None:
            try:
                if path.stat().st_mtime >= older_than:
                    continue
            except OSError:
                continue
        _unlink(str(path))


def _resolved(path: str) -> str:
    try:
        return str(Path(path).resolve())
    except OSError:
        return str(Path(path).absolute())


async def run_sweeper(
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
    leases: AudioLeaseRegistry | None = None,
) -> None:
    # Startup cleanup is run by the application lifespan before requests are
    # accepted; doing it here as a background task could race with an upload.
    while True:
        try:
            await sweep(sessionmaker, settings, leases)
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
