from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from fastapi.testclient import TestClient

from tests.helpers import seed_key, wav_bytes
from voxmancer.api.app import create_app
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


def _completed(client: TestClient) -> str:
    response = client.post(
        "/api/v1/jobs",
        files={"file": ("clip.wav", wav_bytes(), "audio/wav")},
        data={"language": "es"},
    )
    assert response.status_code == 202, response.text
    job_id = response.json()["id"]
    for _ in range(300):
        job = client.get(f"/api/v1/jobs/{job_id}").json()
        if job["status"] == "completed":
            return job_id
        time.sleep(0.01)
    raise AssertionError("job did not complete")


def test_audio_is_streamed_with_range_and_auth(tmp_path: Path) -> None:
    settings = _settings(tmp_path, auth_required=True)
    key = seed_key(settings, scopes="read,write")
    headers = {"Authorization": f"Bearer {key}"}
    with TestClient(create_app(settings)) as client:
        assert (
            client.post(
                "/api/v1/jobs",
                files={"file": ("clip.wav", wav_bytes(), "audio/wav")},
                headers=headers,
            ).status_code
            == 202
        )
        job_id = client.get("/api/v1/jobs", headers=headers).json()["items"][0]["id"]
        for _ in range(300):
            if (
                client.get(f"/api/v1/jobs/{job_id}", headers=headers).json()["status"]
                == "completed"
            ):
                break
            time.sleep(0.01)

        assert client.get(f"/api/v1/jobs/{job_id}/audio").status_code == 401
        full = client.get(f"/api/v1/jobs/{job_id}/audio", headers=headers)
        assert full.status_code == 200, full.text
        assert full.headers["accept-ranges"] == "bytes"
        assert full.headers["cache-control"] == "private, no-store"
        assert full.content

        partial = client.get(
            f"/api/v1/jobs/{job_id}/audio",
            headers={**headers, "Range": "bytes=0-9"},
        )
        assert partial.status_code == 206, partial.text
        assert len(partial.content) == 10

        with sqlite3.connect(settings.data_dir / "voxmancer.db") as db:
            db.execute("UPDATE audio_assets SET path=''")
            db.commit()
        expired = client.get(f"/api/v1/jobs/{job_id}/audio", headers=headers)
        assert expired.status_code == 410
        assert expired.json()["error"]["code"] == "audio_expired"


def test_transcript_editing_keeps_raw_text(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        job_id = _completed(client)
        edited = client.patch(
            f"/api/v1/jobs/{job_id}/result",
            json={"segments": [{"index": 0, "text": "texto editado"}]},
        )
        assert edited.status_code == 200, edited.text
        payload = edited.json()
        assert payload["text"] == "texto editado"
        assert payload["segments"][0]["text"] == "texto editado"
        assert payload["segments"][0]["edited"] == "texto editado"
        assert payload["segments"][0]["original"] == "hola mundo"

        with sqlite3.connect(settings.data_dir / "voxmancer.db") as db:
            raw, edited_db = db.execute(
                "SELECT text_raw, text_edited FROM segments WHERE job_id=? AND idx=0",
                (job_id,),
            ).fetchone()
        assert raw == "hola mundo"
        assert edited_db == "texto editado"

        reset = client.patch(
            f"/api/v1/jobs/{job_id}/result",
            json={"segments": [{"index": 0, "text": "hola mundo"}]},
        )
        assert reset.status_code == 200
        assert reset.json()["segments"][0]["edited"] is None
        assert reset.json()["segments"][0]["original"] is None

        unknown = client.patch(
            f"/api/v1/jobs/{job_id}/result",
            json={"segments": [{"index": 99, "text": "x"}]},
        )
        assert unknown.status_code == 422
        assert unknown.json()["error"]["code"] == "unknown_segment"

        duplicate = client.patch(
            f"/api/v1/jobs/{job_id}/result",
            json={"segments": [{"index": 0, "text": "a"}, {"index": 0, "text": "b"}]},
        )
        assert duplicate.status_code == 422
        assert duplicate.json()["error"]["code"] == "duplicate_segment"


def test_editing_requires_a_completed_result(tmp_path: Path) -> None:
    settings = _settings(tmp_path, fake_delay_s=0.3)
    with TestClient(create_app(settings)) as client:
        job_id = client.post(
            "/api/v1/jobs", files={"file": ("clip.wav", wav_bytes(), "audio/wav")}
        ).json()["id"]
        response = client.patch(
            f"/api/v1/jobs/{job_id}/result",
            json={"segments": [{"index": 0, "text": "x"}]},
        )
        assert response.status_code == 409


def test_stats_and_system_expose_real_values(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        _completed(client)
        stats = client.get("/api/v1/stats")
        assert stats.status_code == 200, stats.text
        payload = stats.json()
        assert payload["total_jobs"] >= 1
        assert payload["by_status"]["completed"] >= 1
        assert payload["audio_seconds"] > 0
        assert payload["average_rtf"] is not None
        assert payload["completed_last_24h"] >= 1
        assert payload["queue_depth"] == 0

        system = client.get("/api/v1/system")
        assert system.status_code == 200
        payload = system.json()
        assert payload["limits"]["max_upload_bytes"] > 0
        assert payload["limits"]["max_body_bytes"] > payload["limits"]["max_upload_bytes"]
        assert payload["retention"]["audio_s"] > 0
        assert payload["retention"]["transcript_s"] > 0


def test_built_frontend_is_served_without_shadowing_the_api(tmp_path: Path) -> None:
    web = tmp_path / "web"
    (web / "assets").mkdir(parents=True)
    (web / "index.html").write_text("<div id=app>voxmancer-ui</div>", encoding="utf-8")
    (web / "assets" / "app.js").write_text("console.log('ok')", encoding="utf-8")

    settings = _settings(tmp_path, web_dir=web)
    with TestClient(create_app(settings)) as client:
        root = client.get("/")
        assert root.status_code == 200
        assert "voxmancer-ui" in root.text
        spa = client.get("/jobs/abc")
        assert spa.status_code == 200
        assert "voxmancer-ui" in spa.text
        asset = client.get("/assets/app.js")
        assert asset.status_code == 200
        assert "console.log" in asset.text

        api = client.get("/api/v1/engines")
        assert api.status_code == 200
        assert api.json()[0]["id"] == "fake"
        missing = client.get("/api/v1/does-not-exist")
        assert missing.status_code == 404
        assert missing.json() == {"detail": "Not Found"}


def test_openapi_documents_the_web_endpoints(tmp_path: Path) -> None:
    with TestClient(create_app(_settings(tmp_path))) as client:
        paths = client.get("/openapi.json").json()["paths"]
    assert "/api/v1/jobs/{job_id}/audio" in paths
    assert "/api/v1/jobs/{job_id}/result" in paths
    assert "/api/v1/stats" in paths


def test_api_timestamps_are_timezone_aware(tmp_path: Path) -> None:
    from datetime import datetime

    settings = _settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        job_id = _completed(client)
        job = client.get(f"/api/v1/jobs/{job_id}").json()
        for field in ("created_at", "queued_at", "started_at", "finished_at"):
            parsed = datetime.fromisoformat(job[field].replace("Z", "+00:00"))
            assert parsed.tzinfo is not None, field

        created = client.post("/api/v1/keys", json={"name": "tz", "scopes": ["read"]}).json()
        parsed = datetime.fromisoformat(created["created_at"].replace("Z", "+00:00"))
        assert parsed.tzinfo is not None
        listed = client.get("/api/v1/keys").json()[0]
        parsed = datetime.fromisoformat(listed["created_at"].replace("Z", "+00:00"))
        assert parsed.tzinfo is not None
