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
import json
import logging
import re
import shutil
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from voxmancer.api.audio_access import RECENT_ACCESS_GRACE_S, AudioLeaseRegistry
from voxmancer.jobs.aggregates import reconcile_all
from voxmancer.jobs.state import ACTIVE_STATUSES, JobStatus
from voxmancer.models_db import AnalysisJob, Artifact, AudioAsset, Job, Segment, Word
from voxmancer.search import optimize_index
from voxmancer.settings import Settings

log = logging.getLogger(__name__)

ORPHAN_GRACE_S = 60.0

# Atomic artifact writes use ``.{analysis_id}.{uuid}.tmp`` in the artifact
# directory (both ids are 32 lowercase hex characters). Only names matching
# this exact shape are treated as interrupted writes; arbitrary files are never
# removed by this pass.
_TEMP_ARTIFACT_RE = re.compile(r"^\.[0-9a-f]{32}\.[0-9a-f]{32}\.tmp$")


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
        active_analysis_jobs = set(
            await session.scalars(
                select(AnalysisJob.job_id).where(AnalysisJob.status.in_(["queued", "running"]))
            )
        )
        active_audio = set(
            await session.scalars(
                select(Job.audio_id).where(
                    Job.status.in_([s.value for s in ACTIVE_STATUSES])
                    | Job.id.in_(active_analysis_jobs)
                )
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
            if artifact.job_id in active_jobs or artifact.job_id in active_analysis_jobs:
                continue
            if _unlink(artifact.path):
                if artifact.kind == "diarization" or artifact.kind.startswith("llm_"):
                    analysis_id = Path(artifact.path).stem
                    row = await session.get(AnalysisJob, analysis_id)
                    if row is not None:
                        row.result_json = None
                        row.progress = 100
                        # Custom instructions may contain meeting text; they
                        # are part of the derived result and expire with it.
                        row.config_json = _without_instructions(row.config_json)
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
        removed_segments = False
        for job in expired_jobs:
            if job.id in active_analysis_jobs:
                # An active analysis owns the transcript until it finishes.
                continue
            if not await _purge_derived(session, job.id):
                log.warning("could not remove derived analyses for job %s; retrying", job.id)
                continue
            await session.execute(delete(Word).where(Word.job_id == job.id))
            await session.execute(delete(Segment).where(Segment.job_id == job.id))
            job.result_expired = True
            removed_segments = True

        await session.commit()
        if removed_segments:
            try:
                await optimize_index(session)
            except Exception:
                log.exception("FTS5 optimize failed; search keeps working")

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
    async with sessionmaker() as session:
        known_artifacts = set(
            await session.scalars(select(Artifact.path).where(Artifact.path != ""))
        )
    _cleanup_artifact_dir(
        settings,
        known_artifacts,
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
    # Analysis scratch WAVs are always disposable; they are derived from the
    # source audio and never registered as artifacts.
    for path in settings.work_dir.glob("analysis-*.wav"):
        _unlink(str(path))
    # SubprocessDiarizer uses a TemporaryDirectory per run. A crash can leave
    # one behind; it is derived state and never referenced by the database.
    for path in settings.work_dir.glob("voxmancer-diar-*"):
        if path.is_symlink():
            _unlink(str(path))
        elif path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
    # Live segment WAVs are never persisted; anything left at startup belongs
    # to a session that did not clean up.
    live_dir = settings.work_dir / "live"
    if live_dir.is_dir():
        for path in live_dir.glob("*.wav"):
            _unlink(str(path))
    async with sessionmaker() as session:
        known_artifacts = set(
            await session.scalars(select(Artifact.path).where(Artifact.path != ""))
        )
    _cleanup_artifact_dir(settings, known_artifacts, older_than=None)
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


def _cleanup_artifact_dir(
    settings: Settings,
    known_paths: set[str],
    *,
    older_than: float | None,
) -> None:
    """Remove derived artifacts and interrupted temp writes with no database row.

    A file written by a worker that crashed before its commit has no row and
    would otherwise stay on disk forever. The periodic sweep uses a grace
    window so an artifact that is still being written is never deleted; the
    startup pass runs before any request and can remove them immediately.
    Interrupted atomic writes are matched by their exact generated name.
    """
    known = {_resolved(path) for path in known_paths if path}
    directory = settings.artifact_dir
    if not directory.is_dir():
        return
    for path in directory.glob("*.json"):
        if _resolved(str(path)) in known:
            continue
        if older_than is not None:
            try:
                if path.stat().st_mtime >= older_than:
                    continue
            except OSError:
                continue
        _unlink(str(path))
    # Temporary files left by an interrupted atomic write (crash between the
    # write/fsync and ``os.replace``). The database has no row for them, so
    # they are only identifiable by their exact generated name. During the
    # periodic sweep the mtime grace protects a write that is still in flight;
    # the startup pass runs before any request can start one.
    for path in directory.glob(".*.tmp"):
        if not _TEMP_ARTIFACT_RE.match(path.name):
            continue
        if older_than is not None:
            try:
                if path.stat().st_mtime >= older_than:
                    continue
            except OSError:
                continue
        _unlink(str(path))


async def _purge_derived(session: AsyncSession, job_id: str) -> bool:
    """Delete every analysis row and artifact for a transcript.

    Returns ``False`` when a file could not be removed, so the caller retries
    on the next sweep instead of marking the transcript expired while a copy
    of the derived text still exists.
    """
    artifacts = list(await session.scalars(select(Artifact).where(Artifact.job_id == job_id)))
    ok = True
    for artifact in artifacts:
        if not _unlink(artifact.path):
            ok = False
            continue
        await session.delete(artifact)
    if not ok:
        return False
    analyses = list(await session.scalars(select(AnalysisJob).where(AnalysisJob.job_id == job_id)))
    for analysis in analyses:
        await session.delete(analysis)
    return True


def _without_instructions(config_json: str) -> str:
    try:
        config = json.loads(config_json or "{}")
    except ValueError:
        return "{}"
    if not isinstance(config, dict):
        return "{}"
    config.pop("instructions", None)
    config.pop("completed_tasks", None)
    return json.dumps(config, ensure_ascii=False)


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
