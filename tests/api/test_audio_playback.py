from __future__ import annotations

import asyncio
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from tests.helpers import seed_key, wav_bytes
from voxmancer.api.app import create_app
from voxmancer.api.audio_access import AudioFileResponse, AudioLeaseRegistry, redact_token_query
from voxmancer.api.playback import PlaybackTokenStore
from voxmancer.db import create_engine, create_sessionmaker
from voxmancer.retention import sweep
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


def _auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def _completed(client: TestClient, headers: dict[str, str] | None = None) -> str:
    response = client.post(
        "/api/v1/jobs",
        files={"file": ("clip.wav", wav_bytes(), "audio/wav")},
        data={"language": "es"},
        headers=headers or {},
    )
    assert response.status_code == 202, response.text
    job_id = str(response.json()["id"])
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        job = client.get(f"/api/v1/jobs/{job_id}", headers=headers or {})
        assert job.status_code == 200, job.text
        if job.json()["status"] == "completed":
            return job_id
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} did not complete")


def _audio_path(settings: Settings, job_id: str) -> Path:
    with sqlite3.connect(settings.data_dir / "voxmancer.db") as db:
        row = db.execute("SELECT path FROM audio_assets WHERE id=?", (job_id,)).fetchone()
    assert row is not None and row[0]
    return Path(row[0])


def _issue(client: TestClient, job_id: str, headers: dict[str, str]) -> str:
    response = client.post(f"/api/v1/jobs/{job_id}/audio-token", headers=headers)
    assert response.status_code == 200, response.text
    return str(response.json()["url"])


def _expire_audio(settings: Settings, job_id: str) -> None:
    old = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    with sqlite3.connect(settings.data_dir / "voxmancer.db") as db:
        db.execute(
            "UPDATE audio_assets SET expires_at=?, last_accessed_at=? WHERE id=?",
            (old, old, job_id),
        )
        db.commit()


def _sweep(settings: Settings, leases: AudioLeaseRegistry | None = None) -> None:
    async def run() -> None:
        engine = create_engine(settings)
        try:
            await sweep(create_sessionmaker(engine), settings, leases)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_token_issuance_requires_authentication(tmp_path: Path) -> None:
    settings = _settings(tmp_path, auth_required=True)
    uploader = seed_key(settings, scopes="read,write", name="uploader")
    writer = seed_key(settings, scopes="write", name="writer")
    with TestClient(create_app(settings)) as client:
        job_id = _completed(client, _auth(uploader))

        assert client.post(f"/api/v1/jobs/{job_id}/audio-token").status_code == 401
        denied = client.post(f"/api/v1/jobs/{job_id}/audio-token", headers=_auth(writer))
        assert denied.status_code == 403

        granted = client.post(f"/api/v1/jobs/{job_id}/audio-token", headers=_auth(uploader))
        assert granted.status_code == 200, granted.text
        payload = granted.json()
        assert len(payload["token"]) >= 43  # secrets.token_urlsafe(32) => 256 bits
        assert uploader not in payload["url"]
        assert job_id in payload["url"]
        expires = datetime.fromisoformat(payload["expires_at"].replace("Z", "+00:00"))
        assert expires > datetime.now(UTC)


def test_token_only_get_streams_with_range_semantics(tmp_path: Path) -> None:
    settings = _settings(tmp_path, auth_required=True)
    uploader = seed_key(settings, scopes="read,write", name="uploader")
    with TestClient(create_app(settings)) as client:
        job_id = _completed(client, _auth(uploader))
        url = _issue(client, job_id, _auth(uploader))

        full = client.get(url)
        assert full.status_code == 200, full.text
        assert full.headers["accept-ranges"] == "bytes"
        assert full.headers["cache-control"] == "private, no-store"
        assert full.content

        partial = client.get(url, headers={"Range": "bytes=0-9"})
        assert partial.status_code == 206, partial.text
        assert len(partial.content) == 10

        unsatisfiable = client.get(url, headers={"Range": "bytes=999999-999999"})
        assert unsatisfiable.status_code == 416

        # The header-auth path is unchanged and still works.
        with_header = client.get(f"/api/v1/jobs/{job_id}/audio", headers=_auth(uploader))
        assert with_header.status_code == 200


def test_expired_token_is_rejected(tmp_path: Path) -> None:
    settings = _settings(tmp_path, auth_required=True)
    uploader = seed_key(settings, scopes="read,write", name="uploader")
    with TestClient(create_app(settings)) as client:
        client.app.state.playback_tokens = PlaybackTokenStore(ttl_s=0.5)
        job_id = _completed(client, _auth(uploader))
        url = _issue(client, job_id, _auth(uploader))

        assert client.get(url).status_code == 200
        time.sleep(0.6)
        expired = client.get(url)
        assert expired.status_code == 401
        assert expired.json()["error"]["code"] == "playback_token_invalid"

        assert client.get(url + "x").status_code == 401


def test_token_is_scoped_to_one_job(tmp_path: Path) -> None:
    settings = _settings(tmp_path, auth_required=True)
    uploader = seed_key(settings, scopes="read,write", name="uploader")
    with TestClient(create_app(settings)) as client:
        first = _completed(client, _auth(uploader))
        second = _completed(client, _auth(uploader))
        url = _issue(client, first, _auth(uploader))

        assert client.get(url).status_code == 200
        wrong = client.get(f"/api/v1/jobs/{second}/audio?token={url.split('token=')[-1]}")
        assert wrong.status_code == 401
        assert wrong.json()["error"]["code"] == "playback_token_invalid"


def test_gone_audio_returns_410_with_a_token(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        job_id = _completed(client)
        issued = client.post(f"/api/v1/jobs/{job_id}/audio-token")
        assert issued.status_code == 200
        url = issued.json()["url"]

        _audio_path(settings, job_id).unlink()

        expired = client.get(url)
        assert expired.status_code == 410
        assert expired.json()["error"]["code"] == "audio_expired"
        assert client.post(f"/api/v1/jobs/{job_id}/audio-token").status_code == 410


def test_sweep_during_playback_keeps_the_file_and_returns_410_afterwards(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        job_id = _completed(client)
        audio_path = _audio_path(settings, job_id)
        leases = client.app.state.audio_leases
        leases.acquire(audio_path)

        _expire_audio(settings, job_id)
        _sweep(settings, leases)
        assert audio_path.exists()

        # A real request also acquires and releases its own lease.
        assert client.get(f"/api/v1/jobs/{job_id}/audio").status_code == 200

        leases.release(audio_path)
        _expire_audio(settings, job_id)  # drop the recent-access grace too
        _sweep(settings, leases)
        assert not audio_path.exists()

        gone = client.get(f"/api/v1/jobs/{job_id}/audio")
        assert gone.status_code == 410
        assert gone.json()["error"]["code"] == "audio_expired"


def test_recent_access_defers_the_sweep_without_a_lease(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        job_id = _completed(client)
        assert client.get(f"/api/v1/jobs/{job_id}/audio").status_code == 200
        audio_path = _audio_path(settings, job_id)

    old = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    with sqlite3.connect(settings.data_dir / "voxmancer.db") as db:
        db.execute("UPDATE audio_assets SET expires_at=? WHERE id=?", (old, job_id))
        db.commit()

    _sweep(settings)
    assert audio_path.exists()  # touched by the playback above

    with sqlite3.connect(settings.data_dir / "voxmancer.db") as db:
        db.execute("UPDATE audio_assets SET last_accessed_at=? WHERE id=?", (old, job_id))
        db.commit()
    _sweep(settings)
    assert not audio_path.exists()


def test_delete_during_playback_returns_409(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        job_id = _completed(client)
        audio_path = _audio_path(settings, job_id)
        leases = client.app.state.audio_leases
        leases.acquire(audio_path)

        blocked = client.delete(f"/api/v1/jobs/{job_id}")
        assert blocked.status_code == 409
        assert blocked.json()["error"]["code"] == "audio_in_use"
        assert audio_path.exists()

        leases.release(audio_path)
        assert client.delete(f"/api/v1/jobs/{job_id}").status_code == 204
        assert not audio_path.exists()


def test_token_query_is_redacted_for_access_logs() -> None:
    scope: dict[str, Any] = {"query_string": b"token=secret-value&v=1"}
    redact_token_query(scope)
    assert scope["query_string"] == b"token=<redacted>"
    assert b"secret-value" not in scope["query_string"]

    untouched: dict[str, Any] = {"query_string": b"v=1"}
    redact_token_query(untouched)
    assert untouched["query_string"] == b"v=1"


def test_lease_is_released_when_client_disconnects(tmp_path: Path) -> None:
    from starlette.types import Message

    audio = tmp_path / "clip.wav"
    audio.write_bytes(wav_bytes())
    registry = AudioLeaseRegistry()
    key = registry.acquire(audio)
    response = AudioFileResponse(
        audio,
        media_type="audio/wav",
        lease_registry=registry,
        lease_key=key,
    )

    async def receive() -> Message:
        # Block like a real connection; returning immediately would make
        # Starlette's disconnect listener spin.
        await asyncio.sleep(3600)
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        if message["type"] == "http.response.start":
            raise RuntimeError("client disconnected")

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/audio",
        "headers": [],
        "query_string": b"",
        "http_version": "1.1",
    }

    async def run() -> None:
        try:
            await response(scope, receive, send)
        except RuntimeError:
            pass

    asyncio.run(run())
    assert registry.is_active(audio) is False
