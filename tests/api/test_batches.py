from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from tests.conftest import wav_bytes
from voxmancer.api.app import create_app
from voxmancer.settings import Settings


@pytest.fixture
def slow_client(tmp_path) -> TestClient:
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        fake_delay_s=0.2,
        max_concurrent_jobs=1,
    )
    with TestClient(create_app(settings)) as client:
        yield client


def _queued_jobs(client: TestClient, count: int) -> list[str]:
    ids: list[str] = []
    for _ in range(count):
        response = client.post(
            "/api/v1/jobs",
            files={"file": ("clip.wav", wav_bytes(), "audio/wav")},
            data={"language": "es"},
        )
        assert response.status_code == 202, response.text
        ids.append(response.json()["id"])
    return ids


def test_batch_creation_priority_and_cancellation(slow_client: TestClient) -> None:
    job_ids = _queued_jobs(slow_client, 3)
    response = slow_client.post(
        "/api/v1/batches",
        json={"job_ids": job_ids, "name": "lote", "priority": 5},
    )
    assert response.status_code == 201, response.text
    batch = response.json()
    assert batch["total_jobs"] == 3
    assert batch["priority"] == 5

    for job_id in job_ids:
        job = slow_client.get(f"/api/v1/jobs/{job_id}").json()
        assert job["batch_id"] == batch["id"]

    cancelled = slow_client.post(f"/api/v1/batches/{batch['id']}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] in {"cancelled", "running", "completed"}

    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        status = slow_client.get(f"/api/v1/batches/{batch['id']}").json()
        if status["status"] in {"completed", "failed", "cancelled"}:
            break
        time.sleep(0.05)
    assert status["queued_jobs"] == 0
    assert status["cancelled_jobs"] + status["completed_jobs"] + status["failed_jobs"] == 3


def test_batch_rejects_invalid_jobs_atomically(slow_client: TestClient) -> None:
    job_ids = _queued_jobs(slow_client, 1)
    response = slow_client.post(
        "/api/v1/batches",
        json={"job_ids": [*job_ids, "missing"], "priority": 0},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "batch_invalid_job"
    assert slow_client.get("/api/v1/batches").json() == []


def test_batch_rejects_out_of_range_priority(slow_client: TestClient) -> None:
    job_ids = _queued_jobs(slow_client, 1)
    response = slow_client.post("/api/v1/batches", json={"job_ids": job_ids, "priority": 99})
    assert response.status_code == 422
