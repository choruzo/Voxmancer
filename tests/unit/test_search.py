from __future__ import annotations

import pytest
from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from voxmancer.db import create_engine, create_sessionmaker, init_db
from voxmancer.models_db import Job, Segment
from voxmancer.search import InvalidQuery, build_match_query, ensure_index, search
from voxmancer.settings import Settings


def test_match_query_quotes_tokens_and_prefixes_last() -> None:
    assert build_match_query("hola mundo") == '"hola" AND "mundo"*'
    assert build_match_query('say "hi"') == '"say" AND """hi"""*'


def test_match_query_limits_terms() -> None:
    with pytest.raises(InvalidQuery):
        build_match_query(" ".join(["a"] * 13))
    with pytest.raises(InvalidQuery):
        build_match_query("   ")
    with pytest.raises(InvalidQuery):
        build_match_query("x" * 65)


@pytest.mark.asyncio
async def test_like_mode_finds_edited_text_and_builds_snippet(tmp_path) -> None:
    settings = Settings(data_dir=tmp_path / "data", engine="fake", allow_fake_engine=True)
    settings.ensure_dirs()
    engine = create_engine(settings)
    try:
        await init_db(engine)
        sessionmaker: async_sessionmaker[AsyncSession] = create_sessionmaker(engine)
        async with sessionmaker() as session:
            session.add(
                Job(
                    id="j1",
                    audio_id=None,
                    status="completed",
                    engine_id="fake",
                    model_id="m",
                    language="es",
                    transcript_mode="verbatim",
                    word_timestamps=True,
                )
            )
            session.add(
                Segment(
                    job_id="j1",
                    idx=0,
                    start_s=0.0,
                    end_s=1.0,
                    text_raw="hola mundo",
                    text_edited="adios mundo",
                )
            )
            await session.commit()

            page = await search(session, "adios", mode="like")
            assert page.total == 1
            assert page.items[0].edited is True
            assert page.items[0].matched_field == "edited"
            assert "[adios]" in page.items[0].snippet

            page = await search(session, "hola", mode="like")
            assert page.total == 1
            assert page.items[0].matched_field == "raw"
            assert "[hola]" in page.items[0].snippet
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_ensure_index_backfills_documents_created_before_m6(tmp_path) -> None:
    settings = Settings(data_dir=tmp_path / "data", engine="fake", allow_fake_engine=True)
    settings.ensure_dirs()
    engine = create_engine(settings)
    try:
        await init_db(engine)
        sessionmaker: async_sessionmaker[AsyncSession] = create_sessionmaker(engine)
        async with sessionmaker() as session:
            session.add(
                Job(
                    id="old",
                    audio_id=None,
                    status="completed",
                    engine_id="fake",
                    model_id="m",
                    language="es",
                    transcript_mode="verbatim",
                    word_timestamps=True,
                )
            )
            await session.flush()
            session.add(
                Segment(
                    job_id="old",
                    idx=0,
                    start_s=0.0,
                    end_s=1.0,
                    text_raw="documento anterior",
                )
            )
            await session.commit()
            mode = await ensure_index(session)
            if mode != "fts5":
                pytest.skip("SQLite without FTS5")
            page = await search(session, "anterior", mode="fts5")
            assert page.total == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_fts_index_tracks_insert_update_and_delete(tmp_path) -> None:
    settings = Settings(data_dir=tmp_path / "data", engine="fake", allow_fake_engine=True)
    settings.ensure_dirs()
    engine = create_engine(settings)
    try:
        await init_db(engine)
        sessionmaker: async_sessionmaker[AsyncSession] = create_sessionmaker(engine)
        async with sessionmaker() as session:
            mode = await ensure_index(session)
            assert mode in {"fts5", "like"}
            if mode != "fts5":
                pytest.skip("SQLite without FTS5")
            session.add(
                Job(
                    id="j1",
                    audio_id=None,
                    status="completed",
                    engine_id="fake",
                    model_id="m",
                    language="es",
                    transcript_mode="verbatim",
                    word_timestamps=True,
                )
            )
            session.add(
                Segment(
                    job_id="j1",
                    idx=0,
                    start_s=0.0,
                    end_s=1.0,
                    text_raw="hola mundo",
                )
            )
            await session.commit()

            page = await search(session, "hola", mode="fts5")
            assert page.total == 1
            assert page.items[0].matched_field == "raw"

            await session.execute(
                update(Segment).where(Segment.job_id == "j1").values(text_edited="adios mundo")
            )
            await session.commit()
            assert (await search(session, "adios", mode="fts5")).total == 1
            assert (await search(session, "adios", mode="fts5")).items[0].matched_field == "edited"

            await session.execute(delete(Segment).where(Segment.job_id == "j1"))
            await session.commit()
            assert (await search(session, "adios", mode="fts5")).total == 0
    finally:
        await engine.dispose()
