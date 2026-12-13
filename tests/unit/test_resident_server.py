"""ADR 0028, FR-32, FR-72. Supervision of isolated loopback workers."""

from __future__ import annotations

import os
import signal
import sys
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Event

import pytest

from voxmancer.engines import resident
from voxmancer.engines.registry import build_registry
from voxmancer.engines.resident import CrispAsrServer
from voxmancer.live.pcm import write_wav
from voxmancer.models import (
    EngineCancelledError,
    EngineError,
    EngineTimeoutError,
    EngineUnavailableError,
    TranscriptionRequest,
    Word,
)
from voxmancer.proc import active_pids
from voxmancer.settings import ResidentPreference, Settings

_SERVER = """
import json, os, sys, time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

if "--version" in sys.argv:
    print("version: test")
    sys.exit()

def arg(key):
    return sys.argv[sys.argv.index(key) + 1]

root = Path(__file__).parent
assert arg("--host") == "127.0.0.1" and arg("--server-workers") == "1"
key = os.environ["CRISPASR_API_KEYS"]
assert key not in sys.argv and "VOXMANCER_LLM_API_KEY" not in os.environ

class Handler(BaseHTTPRequestHandler):
    def send(self, value):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(value).encode())

    def do_GET(self):
        assert self.path == "/health"
        self.send({"backend":"cohere_v2"})

    def do_POST(self):
        if self.headers.get("Authorization") != "Bearer " + key:
            self.send_error(200 if (root/"insecure").exists() else 401)
            return
        assert self.path == "/v1/audio/transcriptions"
        body=self.rfile.read(int(self.headers["Content-Length"]))
        assert b"sample.wav" in body and b"RIFF" in body and b"verbose_json" in body
        (root/str(os.getpid())).touch()
        while (root/"hold").exists():
            time.sleep(.01)
        if (root/"malformed").exists():
            return self.send({"language":"es","segments":[{"text":"x","start":0,"end":"nan"}]})
        self.send({"language":"es","segments":[{"text":"x","start":0,"end":0.95,
                   "words":[{"word":"x","start":0.1,"end":0.9}]}]})

HTTPServer((arg("--host"),int(arg("--port"))),Handler).serve_forever()
"""


def _until(check: Callable[[], bool]) -> None:
    end = time.monotonic() + 5
    while not check():
        if time.monotonic() > end:
            pytest.fail("worker did not reach expected state")
        time.sleep(0.01)


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[CrispAsrServer]:
    binary = tmp_path / "crispasr"
    binary.write_text(f"#!{sys.executable}\n" + _SERVER)
    binary.chmod(0o700)
    model = tmp_path / "asr.gguf"
    model.touch()
    monkeypatch.setattr(resident, "_available", lambda: 4 * 1024**3)
    monkeypatch.setenv("VOXMANCER_LLM_API_KEY", "test-marker")
    settings = Settings(
        engine="crispasr-server",
        data_dir=tmp_path,
        crispasr_bin=binary,
        crispasr_model=model,
        crispasr_sha256=None,
        crispasr_max_concurrency=3,
        max_concurrent_inference=2,
        crispasr_idle_timeout_s=60,
    )
    registry = build_registry(settings)
    server = registry.resident
    assert server is not None
    assert server.capabilities.max_concurrency == 2
    assert registry.default_id == server.id == server.capabilities.id
    try:
        yield server
    finally:
        registry.close()
        assert not active_pids()


@pytest.fixture
def clip(tmp_path: Path, engine: CrispAsrServer) -> TranscriptionRequest:
    path = tmp_path / "input.wav"
    write_wav(path, bytes(32000))
    return TranscriptionRequest(path, engine.model_id, language="es", normalized_pcm=True)


def test_lazy_load_reuse_and_crash_recovery(
    engine: CrispAsrServer, clip: TranscriptionRequest
) -> None:
    assert not active_pids() and engine.health()["ok"]
    first = engine.transcribe(clip)
    assert first.segments[0].words == [Word("x", 0.1, 0.9)]
    (old,) = active_pids()
    preview = engine.transcribe(replace(clip, is_partial=True, word_timestamps=False))
    assert preview.text == first.text and not preview.segments[0].words
    assert active_pids() == {old}
    os.kill(old, signal.SIGKILL)
    _until(lambda: old not in active_pids())
    assert engine.transcribe(clip).segments == first.segments
    assert old not in active_pids()


def test_cancel_one_leave_other_busy_and_reclaim_idle(
    engine: CrispAsrServer, clip: TranscriptionRequest, tmp_path: Path
) -> None:
    marker = tmp_path / "hold"
    marker.touch()
    token = Event()

    def in_decode() -> set[int]:
        return {p for p in active_pids() if (tmp_path / str(p)).is_file()}

    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            a = pool.submit(engine.transcribe_controlled, clip, cancel_event=token, timeout_s=10)
            _until(lambda: len(in_decode()) == 1)
            (victim,) = active_pids()
            b = pool.submit(engine.transcribe, clip)
            _until(lambda: len(in_decode()) == 2)
            with pytest.raises(EngineTimeoutError):
                engine.transcribe_controlled(clip, cancel_event=Event(), timeout_s=0.1)
            assert len(active_pids()) == 2
            token.set()
            with pytest.raises(EngineCancelledError):
                a.result(2)
            assert len(active_pids()) == 1 and victim not in active_pids()
            with pytest.raises(ChildProcessError):
                os.waitpid(victim, os.WNOHANG)
            engine.idle_timeout.save(ResidentPreference(idle_timeout_s=1))
            time.sleep(1.6)
            assert not b.done() and len(active_pids()) == 1
        finally:
            marker.unlink()
        assert b.result(2).text == "x"
    _until(lambda: not active_pids())
    assert engine.transcribe(clip).text == "x"


def test_reap_after_timeout_and_memory_pressure(
    engine: CrispAsrServer,
    clip: TranscriptionRequest,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine.transcribe(clip)
    (tmp_path / "hold").touch()
    with pytest.raises(EngineTimeoutError):
        engine.transcribe_controlled(clip, cancel_event=Event(), timeout_s=0.15)
    assert not active_pids()
    (tmp_path / "hold").unlink()
    assert engine.transcribe(clip).text == "x"
    monkeypatch.setattr(resident, "_available", lambda: 0)
    _until(lambda: not active_pids())
    with pytest.raises(EngineUnavailableError):
        engine.transcribe(clip)
    assert not active_pids()


def test_worker_requires_auth_and_rejects_bad_data(
    engine: CrispAsrServer, clip: TranscriptionRequest, tmp_path: Path
) -> None:
    (tmp_path / "insecure").touch()
    with pytest.raises(EngineUnavailableError):
        engine.transcribe(clip)
    assert not active_pids()
    (tmp_path / "insecure").unlink()
    (tmp_path / "malformed").touch()
    with pytest.raises(EngineError):
        engine.transcribe(clip)
    assert not active_pids()


def test_excess_worker_rss_interrupts_decode_and_allows_reload(
    engine: CrispAsrServer,
    clip: TranscriptionRequest,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hold = tmp_path / "hold"
    hold.touch()
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(engine.transcribe, clip)
        try:
            _until(lambda: any((tmp_path / str(pid)).exists() for pid in active_pids()))
            with monkeypatch.context() as patch:
                patch.setattr(resident, "parse_status_rss", lambda _: 1537 * 1024**2)
                with pytest.raises(EngineUnavailableError):
                    task.result(2)
            assert not active_pids()
        finally:
            hold.unlink()
    assert engine.transcribe(clip).text == "x"


def test_api_changes_timeout_of_an_already_idle_copy(
    tmp_path: Path, engine: CrispAsrServer
) -> None:
    from fastapi.testclient import TestClient

    from tests.helpers import wav_bytes
    from voxmancer.api.app import create_app

    settings = Settings(
        data_dir=tmp_path,
        test_mode=True,
        engine=engine.id,
        crispasr_bin=engine.binary,
        crispasr_model=engine.model_path,
        crispasr_sha256=None,
        crispasr_idle_timeout_s=60,
    )
    with TestClient(create_app(settings)) as client:

        def transcribe() -> None:
            response = client.post(
                "/v1/audio/transcriptions",
                data={"model": engine.model_id, "language": "es"},
                files={"file": ("sample.wav", wav_bytes(1), "audio/wav")},
            )
            assert response.status_code == 200 and response.json()["text"] == "x"

        transcribe()
        (old,) = active_pids()
        assert client.get("/api/v1/system").json()["resident"]["loaded_workers"] == 1
        time.sleep(1.1)
        assert client.put("/api/v1/settings/resident", json={"idle_timeout_s": 1}).is_success
        _until(lambda: not active_pids())
        assert client.get("/api/v1/system").json()["resident"]["loaded_workers"] == 0
        metrics = client.get("/metrics").text
        assert 'voxmancer_resident_stops_total{reason="idle"}' in metrics
        assert 'voxmancer_resident_startup_seconds_count{engine="crispasr-server"' in metrics
        transcribe()
        assert old not in active_pids() and len(active_pids()) == 1
    assert not active_pids()
