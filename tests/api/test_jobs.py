from __future__ import annotations

from pathlib import Path

import pytest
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
        allow_fake_engine=True,
        test_mode=True,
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
        allow_fake_engine=True,
        test_mode=True,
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

    import sqlite3

    with sqlite3.connect(settings.data_dir / "voxmancer.db") as connection:
        artifacts = connection.execute(
            "SELECT path FROM artifacts WHERE job_id = ?", (job_id,)
        ).fetchall()
    assert artifacts == []
    assert not (settings.work_dir / f"{job_id}.wav").exists()


def test_auth_required_and_scopes(tmp_path: Path) -> None:
    from tests.helpers import seed_key

    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        auth_required=True,
    )
    read_key = seed_key(settings, scopes="read")
    metrics_key = seed_key(settings, scopes="metrics", name="prometheus")

    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/engines").status_code == 401
        assert client.get("/metrics").status_code == 401
        authorized = client.get("/api/v1/engines", headers={"Authorization": f"Bearer {read_key}"})
        assert authorized.status_code == 200
        # A read key cannot scrape metrics and a metrics key cannot read jobs.
        assert (
            client.get("/metrics", headers={"Authorization": f"Bearer {read_key}"}).status_code
            == 403
        )
        assert (
            client.get("/metrics", headers={"Authorization": f"Bearer {metrics_key}"}).status_code
            == 200
        )
        assert (
            client.get(
                "/api/v1/engines", headers={"Authorization": f"Bearer {metrics_key}"}
            ).status_code
            == 403
        )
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
        allow_fake_engine=True,
        test_mode=True,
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


def test_openai_requests_share_scheduler(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        max_concurrent_jobs=1,
        fake_delay_s=0.05,
    )
    with TestClient(create_app(settings)) as client:

        def call() -> int:
            return client.post(
                "/v1/audio/transcriptions",
                files={"file": ("clip.wav", wav_bytes(), "audio/wav")},
                data={"model": "fake-model", "language": "es"},
            ).status_code

        with ThreadPoolExecutor(max_workers=10) as pool:
            codes = list(pool.map(lambda _: call(), range(10)))
        assert codes == [200] * 10
        engine = client.app.state.registry.get("fake")
        assert engine.max_active == 1


def test_per_engine_concurrency_cap(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        max_concurrent_jobs=4,
        fake_delay_s=0.05,
    )
    with TestClient(create_app(settings)) as client:

        def call() -> int:
            return client.post(
                "/v1/audio/transcriptions",
                files={"file": ("clip.wav", wav_bytes(), "audio/wav")},
                data={"model": "fake-model", "language": "es"},
            ).status_code

        with ThreadPoolExecutor(max_workers=4) as pool:
            assert list(pool.map(lambda _: call(), range(4))) == [200] * 4
        assert client.app.state.registry.get("fake").max_active == 1


def test_admission_is_atomic(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        max_pending_jobs=1,
        max_concurrent_jobs=1,
        fake_delay_s=0.2,
    )
    with TestClient(create_app(settings)) as client:

        def call() -> int:
            return client.post(
                "/api/v1/jobs",
                files={"file": ("clip.wav", wav_bytes(), "audio/wav")},
                data={"language": "es"},
            ).status_code

        with ThreadPoolExecutor(max_workers=10) as pool:
            codes = list(pool.map(lambda _: call(), range(10)))
        assert codes.count(202) == 1
        assert codes.count(429) == 9


def test_metadata_roundtrip(client: TestClient, wav: bytes) -> None:
    job_id = upload(client, wav).json()["id"]
    wait_for_status(client, job_id, {"completed"})
    payload = client.get(f"/api/v1/jobs/{job_id}/result").json()
    assert payload["engine"]["version"] == "0.0.0"
    assert payload["engine"]["device"] == "cpu"
    assert payload["language_detected"] == "es"
    assert payload["word_timestamps"]["resolution_ms"] == 10
    job = client.get(f"/api/v1/jobs/{job_id}").json()
    assert job["engine_version"] == "0.0.0"
    assert job["word_resolution_ms"] == 10


def test_temperature_rejects_negative_and_nan(client: TestClient, wav: bytes) -> None:
    files = {"file": ("clip.wav", wav, "audio/wav")}
    for value in ("-1", "nan", "inf"):
        response = client.post(
            "/v1/audio/transcriptions",
            files=files,
            data={"model": "fake-model", "temperature": value},
        )
        assert response.status_code == 422, (value, response.text)


def test_timeout_frees_engine_slot(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        fake_delay_s=0.5,
        inference_timeout_s=0.05,
        max_concurrent_jobs=1,
    )
    with TestClient(create_app(settings)) as client:
        first = upload(client, wav_bytes()).json()["id"]
        failed = wait_for_status(client, first, {"failed"}, timeout_s=3)
        assert failed["error_code"] == "engine_timeout"

        # The next job must run: the slot is released only after the engine stops.
        second = upload(client, wav_bytes())
        assert second.status_code == 202
        second_job = wait_for_status(client, second.json()["id"], {"failed", "completed"})
        assert second_job["started_at"] is not None


def test_both_apis_share_the_queue(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        max_concurrent_jobs=1,
        fake_delay_s=0.03,
    )
    with TestClient(create_app(settings)) as client:

        def native() -> int:
            return client.post(
                "/api/v1/jobs",
                files={"file": ("a.wav", wav_bytes(), "audio/wav")},
            ).status_code

        def openai() -> int:
            return client.post(
                "/v1/audio/transcriptions",
                files={"file": ("b.wav", wav_bytes(), "audio/wav")},
                data={"model": "fake-model"},
            ).status_code

        with ThreadPoolExecutor(max_workers=6) as pool:
            codes = list(pool.map(lambda fn: fn(), [native, openai] * 3))
        assert all(code in {200, 202} for code in codes)
        jobs = client.get("/api/v1/jobs?limit=20").json()["items"]
        for job in jobs:
            if job["status"] not in {"completed", "failed", "cancelled"}:
                wait_for_status(client, job["id"], {"completed", "failed", "cancelled"})


def test_auth_concurrent_requests_do_not_deadlock(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from tests.helpers import seed_key

    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        auth_required=True,
    )
    key = seed_key(settings, scopes="read")
    headers = {"Authorization": f"Bearer {key}"}
    with TestClient(create_app(settings)) as client:
        with ThreadPoolExecutor(max_workers=10) as pool:
            codes = list(
                pool.map(
                    lambda _: client.get("/api/v1/engines", headers=headers).status_code,
                    range(10),
                )
            )
        assert codes == [200] * 10


def test_argon2_verifications_are_bounded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor

    import voxmancer.api.deps as deps_module
    from tests.helpers import seed_key

    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        auth_required=True,
        auth_max_concurrent_ops=1,
    )
    key = seed_key(settings, scopes="read")
    headers = {"Authorization": f"Bearer {key}"}
    lock = threading.Lock()
    state = {"active": 0, "max": 0}

    def slow_verify(full_key: str, stored_hash: str) -> bool:
        with lock:
            state["active"] += 1
            state["max"] = max(state["max"], state["active"])
        try:
            time.sleep(0.05)
            return True
        finally:
            with lock:
                state["active"] -= 1

    monkeypatch.setattr(deps_module, "verify_key", slow_verify)
    with TestClient(create_app(settings)) as client:
        with ThreadPoolExecutor(max_workers=6) as pool:
            codes = list(
                pool.map(
                    lambda _: client.get("/api/v1/engines", headers=headers).status_code,
                    range(6),
                )
            )
    assert codes == [200] * 6
    assert state["max"] == 1


def test_terminal_events_do_not_grow(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        fake_delay_s=0.01,
    )
    with TestClient(create_app(settings)) as client:
        for _ in range(5):
            response = client.post(
                "/v1/audio/transcriptions",
                files={"file": ("clip.wav", wav_bytes(), "audio/wav")},
                data={"model": "fake-model"},
            )
            assert response.status_code == 200, response.text
        manager = client.app.state.manager
        assert manager._terminal_events == {}
        assert manager._terminal_waiters == {}


def test_terminal_events_are_cleaned_after_a_timeout(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        fake_delay_s=0.5,
        request_timeout_s=0.05,
    )
    with TestClient(create_app(settings)) as client:
        response = client.post(
            "/v1/audio/transcriptions",
            files={"file": ("clip.wav", wav_bytes(), "audio/wav")},
            data={"model": "fake-model"},
        )
        assert response.status_code == 504, response.text
        manager = client.app.state.manager
        assert manager._terminal_events == {}
        assert manager._terminal_waiters == {}

        job = client.get("/api/v1/jobs").json()["items"][0]
        if job["status"] not in {"completed", "failed", "cancelled"}:
            cancelled = client.post(f"/api/v1/jobs/{job['id']}/cancel")
            assert cancelled.status_code in {202, 409}, cancelled.text
            wait_for_status(client, job["id"], {"completed", "failed", "cancelled"}, timeout_s=3)
        assert manager._terminal_events == {}
        assert manager._terminal_waiters == {}
