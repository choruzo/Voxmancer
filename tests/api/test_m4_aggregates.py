from __future__ import annotations

import asyncio
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from tests.helpers import wait_for_status, wav_bytes
from voxmancer.api.app import create_app
from voxmancer.db import create_engine, create_sessionmaker
from voxmancer.jobs.aggregates import reconcile_all, record_terminal_job
from voxmancer.settings import Settings


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "data_dir": tmp_path / "data",
        "engine": "fake",
        "allow_fake_engine": True,
        "test_mode": True,
        "host": "127.0.0.1",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def _submit(client: TestClient) -> str:
    response = client.post(
        "/api/v1/jobs",
        files={"file": ("clip.wav", wav_bytes(), "audio/wav")},
        data={"language": "es"},
    )
    assert response.status_code == 202, response.text
    return str(response.json()["id"])


def _completed(client: TestClient) -> str:
    before = _historical(client)["total_jobs"]
    job_id = _submit(client)
    wait_for_status(client, job_id, {"completed"})
    # The terminal transition is committed before the historical aggregate;
    # the aggregate is idempotent and reconciled later if it fails. Wait for
    # the observable counter instead of assuming the same instant.
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if _historical(client)["total_jobs"] > before:
            break
        time.sleep(0.02)
    return job_id


def _historical(client: TestClient) -> dict[str, object]:
    response = client.get("/api/v1/stats")
    assert response.status_code == 200, response.text
    return response.json()["historical"]  # type: ignore[no-any-return]


def _wait_historical(client: TestClient, field: str, value: object) -> dict[str, object]:
    deadline = time.monotonic() + 2.0
    historical: dict[str, object] = {}
    while time.monotonic() < deadline:
        historical = _historical(client)
        if historical.get(field) == value:
            return historical
        time.sleep(0.02)
    return historical


def _run_async(coro_factory):
    async def _run():
        return await coro_factory()

    return asyncio.run(_run())


def _aggregate_replays(settings: Settings, job_id: str) -> tuple[bool, bool, int, int]:
    engine = create_engine(settings)

    async def scenario():
        try:
            sessionmaker = create_sessionmaker(engine)
            async with sessionmaker() as session:
                first = await record_terminal_job(session, job_id)
                second = await record_terminal_job(session, job_id)
            async with sessionmaker() as session:
                r1 = await reconcile_all(session)
                r2 = await reconcile_all(session)
            return first, second, r1, r2
        finally:
            await engine.dispose()

    return _run_async(scenario)  # type: ignore[no-any-return]


def test_terminal_jobs_are_counted(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        _completed(client)
        historical = _historical(client)

    assert historical["total_jobs"] == 1
    assert historical["completed_jobs"] == 1
    assert historical["failed_jobs"] == 0
    assert historical["cancelled_jobs"] == 0
    assert historical["audio_seconds"] > 0
    assert historical["inference_seconds"] > 0
    assert historical["average_rtf"] is not None
    assert historical["weighted_rtf"] is not None


def test_historical_survives_job_deletion(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        job_id = _completed(client)
        before = _historical(client)
        assert before["total_jobs"] == 1

        assert client.delete(f"/api/v1/jobs/{job_id}").status_code == 204
        retained = client.get("/api/v1/stats").json()["retained"]
        after = _historical(client)

    assert retained["total_jobs"] == 0
    assert after["total_jobs"] == 1
    assert after["completed_jobs"] == 1
    assert after["audio_seconds"] == before["audio_seconds"]


def test_restart_and_replay_do_not_double_count(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        job_id = _completed(client)
        first = _historical(client)

    # A restart reconciles from scratch; the marker keeps the count stable.
    with TestClient(create_app(settings)) as client:
        restarted = _historical(client)
        assert restarted["total_jobs"] == first["total_jobs"] == 1

        first_call, second_call, reconcile_1, reconcile_2 = _aggregate_replays(settings, job_id)
        assert first_call is False  # already recorded by the transition
        assert second_call is False
        assert reconcile_1 == 0
        assert reconcile_2 == 0
        assert _historical(client)["total_jobs"] == 1

    with sqlite3.connect(settings.data_dir / "voxmancer.db") as db:
        markers = db.execute(
            "SELECT COUNT(*) FROM job_stat_events WHERE job_id=?", (job_id,)
        ).fetchone()[0]
        totals = db.execute("SELECT total_jobs, completed_jobs FROM job_aggregates").fetchone()
    assert markers == 1
    assert totals == (1, 1)


def test_reconcile_does_not_double_count_after_a_crash(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        job_id = _completed(client)

    # Simulate a crash between committing the transition and recording it: the
    # job is terminal, but neither the marker nor the counters exist.
    with sqlite3.connect(settings.data_dir / "voxmancer.db") as db:
        db.execute("DELETE FROM job_stat_events")
        db.execute(
            "UPDATE job_aggregates SET total_jobs=0, completed_jobs=0, failed_jobs=0, "
            "cancelled_jobs=0, audio_seconds=0, inference_seconds=0, rtf_sum=0, rtf_count=0"
        )
        db.commit()

    first_call, second_call, reconcile_1, reconcile_2 = _aggregate_replays(settings, job_id)
    assert first_call is True
    assert second_call is False
    assert reconcile_1 == 0
    assert reconcile_2 == 0

    with TestClient(create_app(settings)) as client:
        historical = _historical(client)
    assert historical["total_jobs"] == 1
    assert historical["completed_jobs"] == 1


def test_failed_and_cancelled_counters(tmp_path: Path) -> None:
    failing = _settings(tmp_path, fake_fail=True)
    with TestClient(create_app(failing)) as client:
        job_id = _submit(client)
        wait_for_status(client, job_id, {"failed"})
        failed = _wait_historical(client, "failed_jobs", 1)
    assert failed["failed_jobs"] == 1
    assert failed["completed_jobs"] == 0
    assert failed["audio_seconds"] == 0.0

    delaying = _settings(tmp_path, fake_delay_s=5.0, max_concurrent_jobs=1)
    with TestClient(create_app(delaying)) as client:
        job_id = _submit(client)
        wait_for_status(client, job_id, {"running"})
        assert client.post(f"/api/v1/jobs/{job_id}/cancel").status_code == 202
        wait_for_status(client, job_id, {"cancelled"})
        cancelled = _wait_historical(client, "cancelled_jobs", 1)
    assert cancelled["failed_jobs"] == 1
    assert cancelled["cancelled_jobs"] == 1


def test_historical_weighted_and_arithmetic_rtf_are_distinct(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        # Seed measured values: arithmetic mean of (0.5, 2.0) is 1.25, while the
        # duration-weighted RTF is 70 / 110.
        with sqlite3.connect(settings.data_dir / "voxmancer.db") as db:
            db.execute(
                "INSERT OR REPLACE INTO job_aggregates "
                "(id, total_jobs, completed_jobs, failed_jobs, cancelled_jobs, "
                "audio_seconds, inference_seconds, rtf_sum, rtf_count, updated_at) "
                "VALUES (1, 2, 2, 0, 0, 110.0, 70.0, 2.5, 2, ?)",
                (datetime.now(UTC).isoformat(),),
            )
            db.commit()

        stats = client.get("/api/v1/stats").json()

    historical = stats["historical"]
    assert historical["average_rtf"] == 1.25
    assert historical["weighted_rtf"] == 70.0 / 110.0
    assert historical["average_rtf"] != historical["weighted_rtf"]
    assert historical["inference_seconds"] == 70.0
    assert historical["audio_seconds"] == 110.0
    # The retained block must not inherit the synthetic historical row.
    assert stats["retained"]["total_jobs"] == 0
    assert stats["retained"]["average_rtf"] is None


def test_historical_is_empty_before_any_job(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        historical = _historical(client)

    assert historical["total_jobs"] == 0
    assert historical["completed_jobs"] == 0
    assert historical["audio_seconds"] == 0.0
    assert historical["average_rtf"] is None
    assert historical["weighted_rtf"] is None
    assert historical["since"] is None


def test_active_jobs_are_not_counted(tmp_path: Path) -> None:
    settings = _settings(tmp_path, fake_delay_s=5.0, max_concurrent_jobs=1)
    with TestClient(create_app(settings)) as client:
        job_id = _submit(client)
        wait_for_status(client, job_id, {"running"})
        assert _historical(client)["total_jobs"] == 0
        assert client.post(f"/api/v1/jobs/{job_id}/cancel").status_code == 202
        wait_for_status(client, job_id, {"cancelled"}, timeout_s=5)
        assert _historical(client)["total_jobs"] == 1
