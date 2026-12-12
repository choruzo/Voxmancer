from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from voxmancer.db import create_engine, create_sessionmaker, init_db
from voxmancer.live.persist import LivePersister
from voxmancer.live.protocol import LiveConfig
from voxmancer.models_db import Job, Segment, Word
from voxmancer.settings import Settings


def _payload() -> dict:
    return {
        "session_id": "s1",
        "text": "hola mundo",
        "duration_s": 4.5,
        "complete": False,
        "integrity": {
            "complete": False,
            "status": "incomplete",
            "empty_segments": 1,
            "frames_lost": 2,
        },
        "config": {
            "engine": "fake",
            "model": "fake-model",
            "language": "es",
            "partials": False,
            "frame_ms": 100,
        },
        "segments": [
            {
                "segment_id": 0,
                "start_s": 0.0,
                "end_s": 1.0,
                "text": "hola",
                "segments": [
                    {
                        "index": 0,
                        "start": 0.1,
                        "end": 0.9,
                        "text": "hola",
                        "words": [{"text": "hola", "start": 0.1, "end": 0.9}],
                    }
                ],
            },
            {
                "segment_id": 1,
                "start_s": 1.0,
                "end_s": 2.0,
                "text": "mundo",
                "segments": [
                    {
                        "index": 0,
                        "start": 1.1,
                        "end": 1.9,
                        "text": "mundo",
                        "words": [{"text": "mundo", "start": 1.1, "end": 1.9}],
                    }
                ],
            },
        ],
    }


def test_live_config_does_not_persist_by_default() -> None:
    assert LiveConfig(model="m").persist is False
    assert LiveConfig(model="m", persist=True).persist is True


@pytest.mark.asyncio
async def test_persister_materializes_job_and_preserves_integrity(tmp_path) -> None:
    settings = Settings(data_dir=tmp_path / "data", engine="fake", allow_fake_engine=True)
    settings.ensure_dirs()
    engine = create_engine(settings)
    try:
        await init_db(engine)
        sessionmaker = create_sessionmaker(engine)
        persister = LivePersister(sessionmaker)
        job_id = await persister(_payload())

        async with sessionmaker() as session:
            job = await session.get(Job, job_id)
            assert job is not None
            assert job.source == "live"
            assert job.audio_id is None
            assert job.status == "completed"
            assert job.engine_id == "fake"
            assert job.model_id == "fake-model"
            integrity = json.loads(job.integrity_json or "{}")
            assert integrity["complete"] is False
            assert integrity["session_id"] == "s1"
            assert integrity["frame_ms"] == 100

            segments = list(
                await session.scalars(
                    select(Segment).where(Segment.job_id == job_id).order_by(Segment.idx)
                )
            )
            assert [segment.text_raw for segment in segments] == ["hola", "mundo"]
            assert segments[0].start_s == 0.1

            words = list(await session.scalars(select(Word).where(Word.job_id == job_id)))
            assert {word.text for word in words} == {"hola", "mundo"}
    finally:
        await engine.dispose()
