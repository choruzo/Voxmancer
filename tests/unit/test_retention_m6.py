from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from voxmancer.db import create_engine, create_sessionmaker, init_db
from voxmancer.models_db import AnalysisJob, Artifact, AudioAsset, Job, Segment
from voxmancer.retention import cleanup_orphans, sweep
from voxmancer.settings import Settings


def _settings(tmp_path, **overrides) -> Settings:
    values = dict(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        retention_transcript_s=0,
        retention_artifact_s=0,
    )
    values.update(overrides)
    return Settings(**values)


async def _seed(sessionmaker, settings: Settings, *, analysis_status: str) -> tuple[str, Path]:
    settings.ensure_dirs()
    now = datetime.now(UTC)
    audio_path = settings.audio_dir / "audio.bin"
    audio_path.write_bytes(b"audio")
    artifact_path = settings.artifact_dir / "analysis.json"
    artifact_path.write_text('{"result": "privado"}', encoding="utf-8")
    job_id = "job1"
    async with sessionmaker() as session:
        session.add(
            AudioAsset(
                id="audio1",
                sha256="0" * 64,
                path=str(audio_path),
                size_bytes=5,
                duration_s=1.0,
                sample_rate=16000,
                channels=1,
                expires_at=now - timedelta(seconds=1),
            )
        )
        session.add(
            Job(
                id=job_id,
                audio_id="audio1",
                status="completed",
                engine_id="fake",
                model_id="fake",
                progress=100,
                finished_at=now - timedelta(seconds=10),
            )
        )
        await session.flush()
        session.add(
            Segment(
                job_id=job_id,
                idx=0,
                start_s=0.0,
                end_s=1.0,
                text_raw="texto privado",
            )
        )
        session.add(
            AnalysisJob(
                id="analysis1",
                job_id=job_id,
                kind="llm",
                profile="summary",
                status=analysis_status,
                config_json=json.dumps({"profile": "summary", "instructions": "privado"}),
                result_json=json.dumps({"result": "privado"}),
            )
        )
        session.add(
            Artifact(
                job_id=job_id,
                kind="llm_summary",
                path=str(artifact_path),
                size_bytes=20,
                sha256="0" * 64,
                expires_at=now - timedelta(seconds=1),
            )
        )
        await session.commit()
    return job_id, artifact_path


@pytest.mark.asyncio
async def test_active_analysis_protects_transcript_and_audio(tmp_path) -> None:
    settings = _settings(tmp_path)
    engine = create_engine(settings)
    try:
        await init_db(engine)
        sessionmaker = create_sessionmaker(engine)
        job_id, artifact = await _seed(sessionmaker, settings, analysis_status="queued")
        await sweep(sessionmaker, settings)
        async with sessionmaker() as session:
            job = await session.get(Job, job_id)
            assert job is not None
            assert job.result_expired is False
            segments = list(await session.scalars(select(Segment).where(Segment.job_id == job_id)))
            assert segments
            assert artifact.exists()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_expiry_purges_derived_rows_files_and_instructions(tmp_path) -> None:
    settings = _settings(tmp_path)
    engine = create_engine(settings)
    try:
        await init_db(engine)
        sessionmaker = create_sessionmaker(engine)
        job_id, artifact = await _seed(sessionmaker, settings, analysis_status="succeeded")
        await sweep(sessionmaker, settings)
        async with sessionmaker() as session:
            job = await session.get(Job, job_id)
            assert job is not None and job.result_expired is True
            assert not list(await session.scalars(select(Segment).where(Segment.job_id == job_id)))
            assert not list(
                await session.scalars(select(AnalysisJob).where(AnalysisJob.job_id == job_id))
            )
            assert not list(
                await session.scalars(select(Artifact).where(Artifact.job_id == job_id))
            )
        assert not artifact.exists()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_startup_cleanup_removes_abandoned_diarization_dirs(tmp_path) -> None:
    settings = _settings(tmp_path)
    engine = create_engine(settings)
    try:
        await init_db(engine)
        sessionmaker = create_sessionmaker(engine)
        settings.ensure_dirs()
        scratch = settings.work_dir / "voxmancer-diar-abandoned"
        (scratch / "nested").mkdir(parents=True)
        (scratch / "request.json").write_text("{}", encoding="utf-8")
        await cleanup_orphans(sessionmaker, settings)
        assert not scratch.exists()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_startup_cleanup_removes_unreferenced_analysis_artifacts(tmp_path) -> None:
    settings = _settings(tmp_path)
    engine = create_engine(settings)
    try:
        await init_db(engine)
        sessionmaker = create_sessionmaker(engine)
        settings.ensure_dirs()
        orphan = settings.artifact_dir / "orphan.json"
        orphan.write_text("{}", encoding="utf-8")
        await cleanup_orphans(sessionmaker, settings)
        assert not orphan.exists()
    finally:
        await engine.dispose()


def _temp_name() -> str:
    return "." + "a" * 32 + "." + "b" * 32 + ".tmp"


@pytest.mark.asyncio
async def test_startup_cleanup_removes_interrupted_atomic_writes_only(tmp_path) -> None:
    settings = _settings(tmp_path)
    engine = create_engine(settings)
    try:
        await init_db(engine)
        sessionmaker = create_sessionmaker(engine)
        settings.ensure_dirs()
        interrupted = settings.artifact_dir / _temp_name()
        interrupted.write_text('{"turns": [', encoding="utf-8")
        unrelated_tmp = settings.artifact_dir / ".notes.tmp"
        unrelated_tmp.write_text("keep", encoding="utf-8")
        unrelated = settings.artifact_dir / "notes.txt"
        unrelated.write_text("keep", encoding="utf-8")
        await cleanup_orphans(sessionmaker, settings)
        assert not interrupted.exists()
        assert unrelated_tmp.exists()
        assert unrelated.exists()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_sweep_protects_an_in_flight_write_and_retries_later(tmp_path) -> None:
    settings = _settings(tmp_path)
    engine = create_engine(settings)
    try:
        await init_db(engine)
        sessionmaker = create_sessionmaker(engine)
        settings.ensure_dirs()
        temporary = settings.artifact_dir / _temp_name()
        temporary.write_text('{"turns": [', encoding="utf-8")
        await sweep(sessionmaker, settings)
        assert temporary.exists()  # recently written: still in flight
        old = datetime.now(UTC).timestamp() - 10 * 60
        os.utime(temporary, (old, old))
        await sweep(sessionmaker, settings)
        assert not temporary.exists()
    finally:
        await engine.dispose()
