from __future__ import annotations

import asyncio
from threading import Event as ThreadEvent
from typing import Any, cast

import pytest
from sqlalchemy import select

from voxmancer.analysis.manager import AnalysisCancelled, AnalysisManager
from voxmancer.db import create_engine, create_sessionmaker, init_db
from voxmancer.models_db import AnalysisJob, Job
from voxmancer.settings import Settings


def _manager(tmp_path) -> AnalysisManager:
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        analysis_timeout_s=30,
    )
    return AnalysisManager(settings, cast(Any, None), blocking_runner=cast(Any, None))


def test_a_worker_that_outlives_the_grace_keeps_its_slot_until_it_exits(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr("voxmancer.analysis.manager._WORKER_EXIT_GRACE_S", 0.05)
    manager = _manager(tmp_path)
    release = asyncio.Event()
    cancel = asyncio.Event()
    thread_event = ThreadEvent()

    async def ignores_cancellation() -> None:
        # A blocking backend that does not honour the thread event. The
        # coroutine only returns when the test releases it.
        await release.wait()

    async def run() -> None:
        manager._active_sem = asyncio.Semaphore(1)
        await manager._active_sem.acquire()
        cancel.set()
        with pytest.raises(AnalysisCancelled):
            await manager._run_cancellable(
                ignores_cancellation,
                cancel,
                analysis_id="analysis-1",
                thread_event=thread_event,
            )
        # The grace period expired, so the permit is still held and the task is
        # recorded as lingering.
        assert manager._active_sem.locked()
        assert "analysis-1" in manager._lingering
        manager._release_slot_when_done("analysis-1")
        assert manager._active_sem.locked()

        release.set()
        lingering = manager._lingering.get("analysis-1")
        if lingering is not None:
            await lingering
        await asyncio.sleep(0.05)
        # The done callback, not the grace timer, released the permit.
        assert not manager._active_sem.locked()
        assert manager._lingering_release == set()

    asyncio.run(run())


def test_a_worker_that_exits_within_the_grace_releases_normally(tmp_path) -> None:
    manager = _manager(tmp_path)
    cancel = asyncio.Event()
    thread_event = ThreadEvent()

    async def finishes() -> str:
        while not thread_event.is_set():
            await asyncio.sleep(0.001)
        return "ok"

    async def run() -> None:
        manager._active_sem = asyncio.Semaphore(1)
        await manager._active_sem.acquire()
        cancel.set()
        with pytest.raises(AnalysisCancelled):
            await manager._run_cancellable(
                finishes,
                cancel,
                analysis_id="analysis-2",
                thread_event=thread_event,
            )
        manager._release_slot_when_done("analysis-2")
        assert not manager._active_sem.locked()
        assert "analysis-2" not in manager._lingering

    asyncio.run(run())


def test_start_marks_a_running_analysis_as_worker_restart(tmp_path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        analysis_concurrency=1,
        llm_concurrency=1,
    )
    settings.ensure_dirs()
    engine = create_engine(settings)

    async def run() -> None:
        try:
            await init_db(engine)
            sessionmaker = create_sessionmaker(engine)
            async with sessionmaker() as session:
                session.add(
                    Job(
                        id="j" * 32,
                        status="completed",
                        engine_id="fake",
                        model_id="fake",
                    )
                )
                await session.flush()
                session.add(
                    AnalysisJob(
                        id="a" * 32,
                        job_id="j" * 32,
                        kind="llm",
                        status="running",
                        config_json="{}",
                    )
                )
                await session.commit()
            manager = AnalysisManager(
                settings,
                sessionmaker,
                blocking_runner=cast(Any, None),
                diarizer=cast(Any, None),
                llm_client=cast(Any, None),
            )
            await manager.start()
            async with sessionmaker() as session:
                row = await session.scalar(select(AnalysisJob).where(AnalysisJob.id == "a" * 32))
                assert row is not None
                assert row.status == "failed"
                assert row.error_code == "worker_restart"
            await manager.stop()
        finally:
            await engine.dispose()

    asyncio.run(run())
