from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import select

from voxmancer.db import create_engine, create_sessionmaker, init_db
from voxmancer.live.persist import LivePersister
from voxmancer.models_db import Job, Segment
from voxmancer.settings import Settings


def _payload(session_id: str = "s1") -> dict:
    return {
        "session_id": session_id,
        "complete": True,
        "duration_s": 2.0,
        "integrity": {"complete": True, "status": "complete", "empty_segments": 0},
        "config": {"engine": "fake", "model": "fake-model", "language": "es"},
        "segments": [
            {
                "segment_id": 0,
                "start_s": 0.0,
                "end_s": 2.0,
                "text": "hola",
                "segments": [{"index": 0, "start": 0.0, "end": 2.0, "text": "hola", "words": []}],
            }
        ],
    }


@pytest.mark.asyncio
async def test_live_persist_is_idempotent_by_session(tmp_path) -> None:
    settings = Settings(data_dir=tmp_path / "data", engine="fake", allow_fake_engine=True)
    settings.ensure_dirs()
    engine = create_engine(settings)
    try:
        await init_db(engine)
        sessionmaker = create_sessionmaker(engine)
        persister = LivePersister(sessionmaker)
        first = await persister(_payload())
        second = await persister(_payload())
        assert first == second
        async with sessionmaker() as session:
            jobs = list(await session.scalars(select(Job)))
            segments = list(await session.scalars(select(Segment)))
        assert len(jobs) == 1
        assert len(segments) == 1
        assert jobs[0].live_session_id == "s1"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_live_persist_concurrent_finalizations_create_one_job(tmp_path) -> None:
    settings = Settings(data_dir=tmp_path / "data", engine="fake", allow_fake_engine=True)
    settings.ensure_dirs()
    engine = create_engine(settings)
    try:
        await init_db(engine)
        sessionmaker = create_sessionmaker(engine)
        persister = LivePersister(sessionmaker)
        results = await asyncio.gather(
            persister(_payload("race")),
            persister(_payload("race")),
        )
        assert results[0] == results[1]
        async with sessionmaker() as session:
            assert (await session.scalar(select(Job.id))) is not None
            count = len(list(await session.scalars(select(Job))))
        assert count == 1
    finally:
        await engine.dispose()
