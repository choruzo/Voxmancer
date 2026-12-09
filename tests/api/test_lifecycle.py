from __future__ import annotations

import asyncio
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.helpers import seed_key, wait_for_status, wav_bytes
from voxmancer.api.app import create_app
from voxmancer.db import create_engine, create_sessionmaker
from voxmancer.retention import sweep
from voxmancer.settings import Settings


def _create_completed(client: TestClient) -> str:
    response = client.post(
        "/api/v1/jobs",
        files={"file": ("clip.wav", wav_bytes(), "audio/wav")},
        data={"language": "es"},
    )
    assert response.status_code == 202, response.text
    job_id = response.json()["id"]
    for _ in range(200):
        job = client.get(f"/api/v1/jobs/{job_id}").json()
        if job["status"] == "completed":
            return job_id
        time.sleep(0.02)
    raise AssertionError("job did not complete")


def test_delete_completed_job(client: TestClient) -> None:
    job_id = _create_completed(client)
    audio_files = list((client.app.state.settings.audio_dir).glob("*.bin"))
    assert audio_files

    deleted = client.delete(f"/api/v1/jobs/{job_id}")
    assert deleted.status_code == 204
    assert client.get(f"/api/v1/jobs/{job_id}").status_code == 404
    assert not any(path.exists() for path in audio_files)


def test_retention_sweep_expires_audio_and_transcript(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        retention_transcript_s=0,
    )
    with TestClient(create_app(settings)) as client:
        job_id = _create_completed(client)
        audio_path = next(settings.audio_dir.glob("*.bin"))
        assert audio_path.exists()

    old = datetime.now(UTC) - timedelta(days=1)
    with sqlite3.connect(settings.data_dir / "voxmancer.db") as db:
        db.execute("UPDATE audio_assets SET expires_at=?", (old.isoformat(),))
        db.execute("UPDATE artifacts SET expires_at=?", (old.isoformat(),))
        db.execute("UPDATE jobs SET finished_at=? WHERE id=?", (old.isoformat(), job_id))
        db.commit()

    async def run() -> None:
        engine = create_engine(settings)
        try:
            await sweep(create_sessionmaker(engine), settings)
        finally:
            await engine.dispose()

    asyncio.run(run())
    assert not audio_path.exists()

    with TestClient(create_app(settings)) as client:
        job = client.get(f"/api/v1/jobs/{job_id}").json()
        assert job["result_expired"] is True
        assert client.get(f"/api/v1/jobs/{job_id}/result").status_code == 410


def test_restart_marks_running_job_failed(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        fake_delay_s=0.5,
        inference_timeout_s=5,
    )
    with TestClient(create_app(settings)) as client:
        response = client.post(
            "/api/v1/jobs",
            files={"file": ("clip.wav", wav_bytes(), "audio/wav")},
        )
        job_id = response.json()["id"]
        for _ in range(100):
            if client.get(f"/api/v1/jobs/{job_id}").json()["status"] == "running":
                break
            time.sleep(0.02)

    with TestClient(create_app(settings)) as client:
        job = client.get(f"/api/v1/jobs/{job_id}").json()
        assert job["status"] == "failed"
        assert job["error_code"] == "worker_restart"


def test_network_startup_requires_keys(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="0.0.0.0",
        auth_required=True,
    )
    with pytest.raises(RuntimeError):
        with TestClient(create_app(settings)):
            pass


def test_key_rotation_revokes_old_key(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        auth_required=True,
    )
    admin = seed_key(settings, scopes="read,write,admin")
    headers = {"Authorization": f"Bearer {admin}"}
    with TestClient(create_app(settings)) as client:
        created = client.post(
            "/api/v1/keys",
            json={"name": "worker", "scopes": ["read", "write"]},
            headers=headers,
        )
        assert created.status_code == 201, created.text
        key_id = created.json()["id"]
        key = created.json()["key"]

        rotated = client.post(f"/api/v1/keys/{key_id}/rotate", headers=headers)
        assert rotated.status_code == 200, rotated.text
        new_key = rotated.json()["key"]
        assert new_key != key

        old_auth = client.get("/api/v1/engines", headers={"Authorization": f"Bearer {key}"})
        new_auth = client.get("/api/v1/engines", headers={"Authorization": f"Bearer {new_key}"})
        assert old_auth.status_code == 401
        assert new_auth.status_code == 200


def test_app_requires_migrations_outside_test_mode(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        host="127.0.0.1",
        test_mode=False,
    )
    with pytest.raises(RuntimeError):
        with TestClient(create_app(settings)):
            pass


def test_cancel_queued_job(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        fake_delay_s=0.4,
        max_concurrent_jobs=1,
    )
    with TestClient(create_app(settings)) as client:
        first = client.post(
            "/api/v1/jobs",
            files={"file": ("a.wav", wav_bytes(), "audio/wav")},
        ).json()["id"]
        for _ in range(100):
            if client.get(f"/api/v1/jobs/{first}").json()["status"] == "running":
                break
            time.sleep(0.01)
        second = client.post(
            "/api/v1/jobs",
            files={"file": ("b.wav", wav_bytes(), "audio/wav")},
        ).json()["id"]
        cancelled = client.post(f"/api/v1/jobs/{second}/cancel")
        assert cancelled.status_code == 202
        assert cancelled.json()["status"] == "cancelled"
        assert client.get(f"/api/v1/jobs/{second}/result").status_code == 409


def test_event_sequences_are_unique_after_recovery(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        fake_delay_s=0.4,
    )
    with TestClient(create_app(settings)) as client:
        job_id = client.post(
            "/api/v1/jobs",
            files={"file": ("a.wav", wav_bytes(), "audio/wav")},
        ).json()["id"]
        for _ in range(100):
            if client.get(f"/api/v1/jobs/{job_id}").json()["status"] == "running":
                break
            time.sleep(0.01)

    with TestClient(create_app(settings)):
        pass

    with sqlite3.connect(settings.data_dir / "voxmancer.db") as db:
        duplicate = db.execute(
            "SELECT seq, COUNT(*) FROM job_events WHERE job_id=? GROUP BY seq HAVING COUNT(*)>1",
            (job_id,),
        ).fetchall()
    assert duplicate == []


def test_retention_keeps_reference_when_unlink_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        retention_artifact_s=0,
        retention_audio_s=3600,
    )
    with TestClient(create_app(settings)) as client:
        job_id = _create_completed(client)
        work_file = next(settings.work_dir.glob("*.wav"))
        assert work_file.exists()

    old = datetime.now(UTC) - timedelta(days=1)
    with sqlite3.connect(settings.data_dir / "voxmancer.db") as db:
        db.execute("UPDATE artifacts SET expires_at=?", (old.isoformat(),))
        db.commit()

    original = Path.unlink

    def failing_unlink(self: Path, missing_ok: bool = False) -> None:
        if self == work_file:
            raise OSError("simulated failure")
        original(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", failing_unlink)

    async def run() -> None:
        engine = create_engine(settings)
        try:
            await sweep(create_sessionmaker(engine), settings)
        finally:
            await engine.dispose()

    asyncio.run(run())
    with sqlite3.connect(settings.data_dir / "voxmancer.db") as db:
        count = db.execute("SELECT COUNT(*) FROM artifacts WHERE job_id=?", (job_id,)).fetchone()[0]
    assert count == 1
    assert work_file.exists()

    monkeypatch.setattr(Path, "unlink", original)
    asyncio.run(run())
    assert not work_file.exists()


def test_cancel_during_preprocessing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    import voxmancer.jobs.manager as manager_module

    started = threading.Event()
    release = threading.Event()
    original = manager_module.extract_pcm

    def slow_extract(*args, **kwargs):
        started.set()
        release.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(manager_module, "extract_pcm", slow_extract)
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        max_concurrent_jobs=1,
    )
    with TestClient(create_app(settings)) as client:
        job_id = client.post(
            "/api/v1/jobs", files={"file": ("a.wav", wav_bytes(), "audio/wav")}
        ).json()["id"]
        assert started.wait(2)
        assert client.post(f"/api/v1/jobs/{job_id}/cancel").status_code == 202
        release.set()
        final = wait_for_status(client, job_id, {"cancelled", "failed"}, timeout_s=5)
        assert final["status"] == "cancelled"


def test_cancel_during_postprocessing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    from voxmancer.jobs.manager import JobManager

    started = threading.Event()
    release = threading.Event()
    original = JobManager._persist_result

    async def slow_persist(self, session, job_id, result):
        started.set()
        await asyncio.to_thread(release.wait, 5)
        return await original(self, session, job_id, result)

    monkeypatch.setattr(JobManager, "_persist_result", slow_persist)
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        max_concurrent_jobs=1,
    )
    with TestClient(create_app(settings)) as client:
        job_id = client.post(
            "/api/v1/jobs", files={"file": ("a.wav", wav_bytes(), "audio/wav")}
        ).json()["id"]
        assert started.wait(2)
        assert client.post(f"/api/v1/jobs/{job_id}/cancel").status_code == 202
        release.set()
        final = wait_for_status(client, job_id, {"cancelled", "failed"}, timeout_s=5)
        assert final["status"] == "cancelled"


def test_restart_during_cancellation(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        fake_delay_s=0.5,
    )
    with TestClient(create_app(settings)) as client:
        job_id = client.post(
            "/api/v1/jobs", files={"file": ("a.wav", wav_bytes(), "audio/wav")}
        ).json()["id"]
        for _ in range(100):
            if client.get(f"/api/v1/jobs/{job_id}").json()["status"] == "running":
                break
            time.sleep(0.01)

    with sqlite3.connect(settings.data_dir / "voxmancer.db") as db:
        db.execute(
            "UPDATE jobs SET status='cancelling', cancel_requested=1 WHERE id=?",
            (job_id,),
        )
        db.commit()

    with TestClient(create_app(settings)) as client:
        job = client.get(f"/api/v1/jobs/{job_id}").json()
        assert job["status"] == "cancelled"
        assert job["error_code"] == "worker_restart"


def test_retention_does_not_delete_active_artifact(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        fake_delay_s=0.5,
        retention_artifact_s=0,
        retention_audio_s=3600,
    )
    with TestClient(create_app(settings)) as client:
        job_id = client.post(
            "/api/v1/jobs", files={"file": ("a.wav", wav_bytes(), "audio/wav")}
        ).json()["id"]
        for _ in range(100):
            if client.get(f"/api/v1/jobs/{job_id}").json()["status"] == "running":
                break
            time.sleep(0.01)
        work_file = next(settings.work_dir.glob("*.wav"))
        assert work_file.exists()

        async def run() -> None:
            engine = create_engine(settings)
            try:
                await sweep(create_sessionmaker(engine), settings)
            finally:
                await engine.dispose()

        asyncio.run(run())
        assert work_file.exists()
        with sqlite3.connect(settings.data_dir / "voxmancer.db") as db:
            count = db.execute(
                "SELECT COUNT(*) FROM artifacts WHERE job_id=?", (job_id,)
            ).fetchone()[0]
        assert count == 1
