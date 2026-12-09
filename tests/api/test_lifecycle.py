from __future__ import annotations

import asyncio
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.helpers import seed_key, wav_bytes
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
