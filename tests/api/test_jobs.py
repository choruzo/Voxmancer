from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from tests.conftest import wait_for_status, wav_bytes
from voxmancer.api.app import create_app
from voxmancer.settings import Settings


def upload(client: TestClient, wav: bytes, **data: str):
    return client.post(
        "/api/v1/jobs",
        files={"file": ("clip.wav", wav, "audio/wav")},
        data={"language": "es", **data},
    )


def test_job_lifecycle(client: TestClient, wav: bytes) -> None:
    response = upload(client, wav)
    assert response.status_code == 202, response.text
    job_id = response.json()["id"]

    job = wait_for_status(client, job_id, {"completed"})
    assert job["progress"] == 100
    assert job["engine"] == "fake"
    assert job["rtf"] is not None

    result = client.get(f"/api/v1/jobs/{job_id}/result")
    assert result.status_code == 200, result.text
    payload = result.json()
    assert payload["text"] == "hola mundo"
    assert payload["segments"][0]["words"]
    assert payload["word_timestamps"]["resolution_ms"] == 10

    listing = client.get("/api/v1/jobs").json()
    assert listing["total"] >= 1
    assert any(item["id"] == job_id for item in listing["items"])

    srt = client.get(f"/api/v1/jobs/{job_id}/export/srt")
    assert srt.status_code == 200
    assert "-->" in srt.text


def test_openai_compatibility_and_rejections(client: TestClient, wav: bytes) -> None:
    files = {"file": ("clip.wav", wav, "audio/wav")}
    ok = client.post(
        "/v1/audio/transcriptions",
        files=files,
        data={"model": "fake-model", "language": "es"},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["text"] == "hola mundo"

    verbose = client.post(
        "/v1/audio/transcriptions",
        files=files,
        data={
            "model": "fake-model",
            "language": "es",
            "response_format": "verbose_json",
            "timestamp_granularities[]": "word",
        },
    )
    assert verbose.status_code == 200, verbose.text
    assert verbose.json()["segments"][0]["words"]

    for data in (
        {"model": "fake-model", "prompt": "context"},
        {"model": "fake-model", "hotwords": "voxmancer"},
        {"model": "fake-model", "temperature": "0.7"},
        {"model": "fake-model", "stream": "true"},
        {"model": "fake-model", "response_format": "diarized_json"},
    ):
        response = client.post("/v1/audio/transcriptions", files=files, data=data)
        assert response.status_code == 422, (data, response.text)
        assert response.json()["error"]["code"]


def test_upload_limit_and_invalid_audio(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        host="127.0.0.1",
        max_upload_bytes=1024,
    )
    with TestClient(create_app(settings)) as client:
        too_large = client.post(
            "/api/v1/jobs",
            files={"file": ("big.wav", b"x" * 2048, "audio/wav")},
        )
        assert too_large.status_code == 413

        invalid = client.post(
            "/api/v1/jobs",
            files={"file": ("bad.wav", b"not audio", "audio/wav")},
        )
        assert invalid.status_code == 422
        assert invalid.json()["error"]["code"] == "invalid_audio"


def test_cancel_running_job(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        host="127.0.0.1",
        fake_delay_s=0.4,
        max_concurrent_jobs=1,
        inference_timeout_s=5,
    )
    with TestClient(create_app(settings)) as client:
        response = upload(client, wav_bytes())
        assert response.status_code == 202
        job_id = response.json()["id"]
        wait_for_status(client, job_id, {"running"})

        cancelled = client.post(f"/api/v1/jobs/{job_id}/cancel")
        assert cancelled.status_code == 202, cancelled.text
        assert cancelled.json()["status"] in {"cancelling", "cancelled"}

        final = wait_for_status(client, job_id, {"cancelled", "failed"}, timeout_s=3)
        assert final["status"] == "cancelled"
        assert client.get(f"/api/v1/jobs/{job_id}/result").status_code == 409


def test_auth_required_and_scopes(tmp_path: Path) -> None:
    from tests.helpers import seed_key

    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        host="127.0.0.1",
        auth_required=True,
    )
    read_key = seed_key(settings, scopes="read")

    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/engines").status_code == 401
        authorized = client.get("/api/v1/engines", headers={"Authorization": f"Bearer {read_key}"})
        assert authorized.status_code == 200
        denied = client.post(
            "/api/v1/jobs",
            files={"file": ("clip.wav", wav_bytes(), "audio/wav")},
            headers={"Authorization": f"Bearer {read_key}"},
        )
        assert denied.status_code == 403


def test_metrics_are_exposed(client: TestClient, wav: bytes) -> None:
    response = client.get("/metrics")
    assert response.status_code == 200
    assert "voxmancer_jobs_total" in response.text
    assert "voxmancer_rtf" in response.text


def test_backpressure_rejects_when_queue_full(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        host="127.0.0.1",
        fake_delay_s=0.5,
        max_pending_jobs=1,
        max_concurrent_jobs=1,
        inference_timeout_s=5,
    )
    with TestClient(create_app(settings)) as client:
        first = upload(client, wav_bytes())
        assert first.status_code == 202
        wait_for_status(client, first.json()["id"], {"running"})
        second = upload(client, wav_bytes())
        assert second.status_code == 429
        assert second.json()["error"]["code"] == "queue_full"


def test_openapi_is_available(client: TestClient) -> None:
    response = client.get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    assert "/api/v1/jobs" in paths
    assert "/v1/audio/transcriptions" in paths
    assert "/health" in paths
