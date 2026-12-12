from __future__ import annotations

import array
import math
import time
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from tests.helpers import seed_key
from voxmancer.live.pcm import build_frame
from voxmancer.settings import Settings


def tone(seconds: float, amplitude: float = 0.2) -> bytes:
    data = array.array("h")
    for index in range(int(16_000 * seconds)):
        data.append(int(amplitude * 32767 * math.sin(2 * math.pi * 220 * index / 16_000)))
    return data.tobytes()


def silence(seconds: float) -> bytes:
    return b"\x00\x00" * int(16_000 * seconds)


def frames(pcm: bytes, *, frame_ms: int = 100, start: int = 0) -> Iterator[bytes]:
    block = 16_000 * frame_ms // 1000 * 2
    sequence = start
    for offset in range(0, len(pcm), block):
        chunk = pcm[offset : offset + block]
        if len(chunk) != block:
            break
        yield build_frame(sequence, chunk)
        sequence += 1


def ticket(client: TestClient) -> str:
    response = client.post("/api/v1/live/tickets")
    assert response.status_code == 201, response.text
    return str(response.json()["ticket"])


def hello(token: str, **overrides: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        "model": "fake-model",
        "language": "es",
        "partials": False,
        "frame_ms": 100,
    }
    config.update(overrides.pop("config", {}))
    return {
        "type": "hello",
        "protocol": "voxmancer.live",
        "version": 1,
        "ticket": token,
        "config": config,
        **overrides,
    }


def collect_until(ws: Any, wanted: set[str], limit: int = 100) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for _ in range(limit):
        event = ws.receive_json()
        events.append(event)
        if event["type"] in wanted:
            return events
    raise AssertionError(f"did not receive {wanted}: {events}")


def collect_state(ws: Any, state: str, limit: int = 100) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for _ in range(limit):
        event = ws.receive_json()
        events.append(event)
        if event.get("type") == "state" and event.get("state") == state:
            return events
    raise AssertionError(f"did not reach {state}: {events}")


def wait_live_idle(client: TestClient, timeout_s: float = 10.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        last = client.get("/api/v1/system").json()["live"]
        if last.get("active_sessions") == 0 and last.get("pending_connections") == 0:
            return last
        time.sleep(0.05)
    raise AssertionError(f"live session did not clean up in time: {last}")


def test_ticket_requires_scope_and_is_single_use(client: TestClient) -> None:
    token = ticket(client)
    with client.websocket_connect("/api/v1/live") as ws:
        ws.send_json(hello(token))
        assert ws.receive_json()["type"] == "ready"
        ws.send_json({"type": "stop"})
        collect_until(ws, {"completed"})
    with client.websocket_connect("/api/v1/live") as ws:
        ws.send_json(hello(token))
        error = ws.receive_json()
        assert error["type"] == "error"
        assert error["code"] == "ticket_used"


def test_final_only_session(client: TestClient) -> None:
    token = ticket(client)
    with client.websocket_connect("/api/v1/live") as ws:
        ws.send_json(hello(token))
        ready = ws.receive_json()
        assert ready["type"] == "ready"
        assert ready["config"]["model"] == "fake-model"
        for frame in frames(silence(0.3) + tone(1.2) + silence(0.8)):
            ws.send_bytes(frame)
        ws.send_json({"type": "stop"})
        events = collect_until(ws, {"completed"})
        finals = [event for event in events if event["type"] == "final"]
        assert finals, events
        final = finals[0]
        assert final["text"] == "hola mundo"
        assert final["start_s"] <= 0.3
        assert final["end_s"] >= 1.5
        completed = events[-1]
        assert completed["type"] == "completed"
        assert "hola mundo" in completed["text"]
        assert completed["segments"][0]["segment_id"] == final["segment_id"]
    system = client.get("/api/v1/system").json()
    assert system["live"]["active_sessions"] == 0


def test_pause_rejects_audio_and_resume_works(client: TestClient) -> None:
    token = ticket(client)
    with client.websocket_connect("/api/v1/live") as ws:
        ws.send_json(hello(token))
        ws.receive_json()
        ws.send_bytes(next(frames(tone(0.3))))
        ws.send_json({"type": "pause"})
        collect_state(ws, "paused")
        ws.send_bytes(next(frames(tone(0.2))))
        events = collect_until(ws, {"error"})
        assert events[-1]["code"] == "session_state"
        ws.send_json({"type": "resume"})
        collect_state(ws, "active")
        ws.send_json({"type": "stop"})
        collect_until(ws, {"completed"})


def test_sequence_gap_is_reported_and_split(client: TestClient) -> None:
    token = ticket(client)
    with client.websocket_connect("/api/v1/live") as ws:
        ws.send_json(hello(token))
        ws.receive_json()
        first = list(frames(silence(0.3) + tone(0.8)))
        for payload in first:
            ws.send_bytes(payload)
        sequence = len(first) + 2  # skip one frame
        for payload in frames(silence(0.8), start=sequence):
            ws.send_bytes(payload)
        ws.send_json({"type": "stop"})
        events = collect_until(ws, {"completed"})
        warnings = [event for event in events if event["type"] == "warning"]
        assert any(event["code"] == "sequence_gap" for event in warnings)


def test_origin_is_validated(client: TestClient) -> None:
    token = ticket(client)
    with pytest.raises(WebSocketDisconnect) as excinfo:
        with client.websocket_connect(
            "/api/v1/live", headers={"origin": "https://evil.example"}
        ) as ws:
            ws.send_json(hello(token))
            ws.receive_json()
    assert excinfo.value.code == 4403


def test_session_limit(settings: Settings) -> None:
    settings.live_max_sessions = 1
    from voxmancer.api.app import create_app

    with TestClient(create_app(settings)) as client:
        token1 = ticket(client)
        token2 = ticket(client)
        with client.websocket_connect("/api/v1/live") as ws1:
            ws1.send_json(hello(token1))
            assert ws1.receive_json()["type"] == "ready"
            with client.websocket_connect("/api/v1/live") as ws2:
                ws2.send_json(hello(token2))
                error = ws2.receive_json()
                assert error["type"] == "error"
                assert error["code"] == "session_limit"
            ws1.send_json({"type": "stop"})
            collect_until(ws1, {"completed"})


def test_bad_frame_is_reported(client: TestClient) -> None:
    token = ticket(client)
    with client.websocket_connect("/api/v1/live") as ws:
        ws.send_json(hello(token))
        ws.receive_json()
        ws.send_bytes(b"\x00\x01")
        events = collect_until(ws, {"error"})
        assert events[-1]["code"] == "bad_message"
        ws.send_json({"type": "stop"})
        collect_until(ws, {"completed"})


def test_partial_replaces_text(client: TestClient) -> None:
    token = ticket(client)
    with client.websocket_connect("/api/v1/live") as ws:
        ws.send_json(hello(token, config={"partials": True}))
        ws.receive_json()
        for frame in frames(silence(0.2) + tone(2.5) + silence(0.8)):
            ws.send_bytes(frame)
        ws.send_json({"type": "stop"})
        events = collect_until(ws, {"completed"}, limit=200)
        partials = [event for event in events if event["type"] == "partial"]
        finals = [event for event in events if event["type"] == "final"]
        assert partials, events
        assert finals
        assert all(part["segment_id"] == finals[0]["segment_id"] for part in partials)
        revisions = [part["revision"] for part in partials]
        assert revisions == sorted(revisions)
        assert len(set(revisions)) == len(revisions)


def test_live_config_endpoint(client: TestClient) -> None:
    response = client.get("/api/v1/live/config")
    assert response.status_code == 200
    payload = response.json()
    assert payload["protocol"] == "voxmancer.live"
    assert payload["version"] == 1
    assert payload["sample_rate"] == 16_000
    assert payload["frame_ms_min"] == 20
    assert payload["limits"]["max_sessions"] >= 1
    assert payload["partials_default"] is False
    assert payload["vad"]["kind"] == "energy"
    assert payload["engines"][0]["id"] == "fake"


def test_live_metrics_are_exposed(client: TestClient) -> None:
    token = ticket(client)
    with client.websocket_connect("/api/v1/live") as ws:
        ws.send_json(hello(token))
        ws.receive_json()
        ws.send_json({"type": "stop"})
        collect_until(ws, {"completed"})
    metrics = client.get("/metrics").text
    for name in (
        "voxmancer_live_sessions_active",
        "voxmancer_live_sessions_total",
        "voxmancer_live_frames_total",
        "voxmancer_live_audio_received_seconds_total",
        "voxmancer_live_final_latency_seconds",
        "voxmancer_live_protocol_errors_total",
    ):
        assert name in metrics


def test_disconnect_cleans_temporaries(client: TestClient, settings: Settings) -> None:
    token = ticket(client)
    with client.websocket_connect("/api/v1/live") as ws:
        ws.send_json(hello(token, config={"partials": True}))
        ws.receive_json()
        for frame in frames(silence(0.2) + tone(1.5)):
            ws.send_bytes(frame)
        # Exit without stop: the server cancels the session.
    system = wait_live_idle(client)
    live_dir = settings.data_dir / "work" / "live"
    assert not live_dir.exists() or list(live_dir.glob("*.wav")) == []
    assert system["active_sessions"] == 0


def test_unsupported_model_is_rejected(client: TestClient) -> None:
    token = ticket(client)
    with client.websocket_connect("/api/v1/live") as ws:
        ws.send_json(hello(token, config={"model": "does-not-exist"}))
        error = ws.receive_json()
        assert error["type"] == "error"
        assert error["code"] == "unsupported_config"


def test_ticket_requires_write_scope(settings: Settings) -> None:
    settings.auth_required = True
    settings.test_mode = True
    read_key = seed_key(settings, scopes="read")
    write_key = seed_key(settings, scopes="write", name="writer")
    from voxmancer.api.app import create_app

    with TestClient(create_app(settings)) as client:
        denied = client.post(
            "/api/v1/live/tickets", headers={"Authorization": f"Bearer {read_key}"}
        )
        assert denied.status_code == 403
        allowed = client.post(
            "/api/v1/live/tickets", headers={"Authorization": f"Bearer {write_key}"}
        )
        assert allowed.status_code == 201
        assert allowed.json()["protocol_version"] == 1


def test_failed_final_is_reported_as_incomplete(settings: Settings) -> None:
    settings.fake_fail = True
    settings.engine = "fake"
    settings.allow_fake_engine = True
    from voxmancer.api.app import create_app

    with TestClient(create_app(settings)) as client:
        token = ticket(client)
        with client.websocket_connect("/api/v1/live") as ws:
            ws.send_json(hello(token))
            ws.receive_json()
            for frame in frames(silence(0.2) + tone(1.2) + silence(0.8)):
                ws.send_bytes(frame)
            ws.send_json({"type": "stop"})
            events = collect_until(ws, {"completed"})
            completed = events[-1]
            assert completed["complete"] is False
            assert completed["result_status"] == "incomplete"
            assert completed["integrity"]["failed_segments"] == 1
            assert any(event["type"] == "segment_dropped" for event in events)
        wait_live_idle(client)


def test_buffer_overflow_is_explicit(settings: Settings) -> None:
    settings.live_buffer_seconds = 0.05
    from voxmancer.api.app import create_app

    with TestClient(create_app(settings)) as client:
        token = ticket(client)
        with client.websocket_connect("/api/v1/live") as ws:
            ws.send_json(hello(token))
            ws.receive_json()
            ws.send_bytes(next(frames(tone(0.1))))
            events = collect_until(ws, {"warning"})
            assert events[-1]["code"] == "buffer_overflow"
            ws.send_json({"type": "stop"})
            collect_until(ws, {"completed"})


def test_live_session_is_not_persisted_by_default(client: TestClient) -> None:
    token = ticket(client)
    with client.websocket_connect("/api/v1/live") as ws:
        ws.send_json(hello(token))
        ws.receive_json()
        for frame in frames(silence(0.3) + tone(1.0) + silence(0.6)):
            ws.send_bytes(frame)
        ws.send_json({"type": "stop"})
        completed = collect_until(ws, {"completed"})[-1]
        assert "persisted_job_id" not in completed
    assert client.get("/api/v1/search", params={"q": "hola"}).json()["total"] == 0


def test_live_session_persists_only_when_requested(client: TestClient) -> None:
    token = ticket(client)
    with client.websocket_connect("/api/v1/live") as ws:
        ws.send_json(hello(token, config={"persist": True}))
        ready = ws.receive_json()
        assert ready["type"] == "ready"
        for frame in frames(silence(0.3) + tone(1.2) + silence(0.8)):
            ws.send_bytes(frame)
        ws.send_json({"type": "stop"})
        completed = collect_until(ws, {"completed"})[-1]
        job_id = completed["persisted_job_id"]
        assert completed["complete"] is True

    job = client.get(f"/api/v1/jobs/{job_id}").json()
    assert job["source"] == "live"
    assert job["status"] == "completed"
    assert job["engine"] == "fake"
    assert job["integrity"]["complete"] is True
    assert job["integrity"]["session_id"] == completed["session_id"]

    result = client.get(f"/api/v1/jobs/{job_id}/result").json()
    assert "hola mundo" in result["text"]
    assert result["segments"][0]["start"] < result["segments"][0]["end"]

    audio = client.get(f"/api/v1/jobs/{job_id}/audio")
    assert audio.status_code == 410

    found = client.get("/api/v1/search", params={"q": "hola"}).json()
    assert found["total"] >= 1
