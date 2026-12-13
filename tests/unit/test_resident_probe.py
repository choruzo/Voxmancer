"""ADR 0015, FR-32, NFR-10. Exercise the benchmark adapter without a model."""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from threading import Event, Timer

import pytest

from voxmancer.live.pcm import write_wav
from voxmancer.models import (
    EngineCancelledError,
    EngineError,
    EngineTimeoutError,
    TranscriptionRequest,
    Word,
)
from voxmancer.settings import Settings

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "bench"))

import resident_probe  # noqa: E402

SERVER = """
import json, sys, time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

if "--version" in sys.argv:
    print("version: test")
    sys.exit()

def arg(key):
    return sys.argv[sys.argv.index(key) + 1]

class Handler(BaseHTTPRequestHandler):
    def send(self, data):
        if self.headers.get("Authorization") != "Bearer " + arg("--api-keys"):
            self.send_error(401)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def do_GET(self):
        assert self.path == "/health"
        self.send({"backend": "cohere_v2"})

    def do_POST(self):
        assert self.path == "/v1/audio/transcriptions"
        body = self.rfile.read(int(self.headers["Content-Length"]))
        assert b"verbose_json" in body and b"sample.wav" in body and b"RIFF" in body
        if Path("block").exists():
            time.sleep(20)
        self.send({"language":"es","segments":[{
            "start":0, "end":0.92, "text":"x",
            "words":[{"word":"x","start":0.1,"end":0.8}]
        }]})

assert arg("--host") == "127.0.0.1" and arg("--server-workers") == "1"
HTTPServer((arg("--host"), int(arg("--port"))), Handler).serve_forever()
"""


@pytest.fixture
def engine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[resident_probe.ResidentProbe]:
    monkeypatch.setattr(resident_probe, "mem_available_bytes", lambda: 2**31)
    binary = tmp_path / "fake"
    binary.write_text(f"#!{sys.executable}\n" + SERVER)
    binary.chmod(0o700)
    model = tmp_path / "test.gguf"
    model.touch()
    cfg = Settings(
        test_mode=True,
        data_dir=tmp_path,
        crispasr_bin=binary,
        crispasr_model=model,
        crispasr_sha256=None,
    )
    probe = resident_probe.ResidentProbe(cfg)
    try:
        yield probe
    finally:
        probe.close()


@pytest.fixture
def clip(tmp_path: Path, engine: resident_probe.ResidentProbe) -> TranscriptionRequest:
    path = tmp_path / "internal.wav"
    write_wav(path, b"\x00\x00" * 16000)
    return TranscriptionRequest(path, engine.model_id, language="es", normalized_pcm=True)


def test_scoped_to_benchmark_and_supported_requests(
    engine: resident_probe.ResidentProbe, clip: TranscriptionRequest
) -> None:
    with pytest.raises(ValueError):
        resident_probe.ResidentProbe(Settings(test_mode=False))
    with pytest.raises(EngineError):
        engine.transcribe(replace(clip, transcript_mode="clean"))
    cancel = Event()
    cancel.set()
    with pytest.raises(EngineCancelledError):
        engine.transcribe_controlled(clip, cancel_event=cancel, timeout_s=10)
    assert engine.proc is None


def test_reuses_worker_and_word_offsets(
    engine: resident_probe.ResidentProbe, clip: TranscriptionRequest
) -> None:
    result = engine.transcribe(clip)
    worker = engine.proc
    assert worker is not None
    assert result.segments[0].words == [Word("x", 0.1, 0.8)]
    preview = engine.transcribe(replace(clip, is_partial=True, word_timestamps=False))
    assert preview.text == result.text and not preview.segments[0].words
    assert engine.proc is worker
    engine.close()
    assert worker.returncode is not None


@pytest.mark.parametrize("cancel", [True, False])
def test_interrupt_reaps_exclusive_worker_before_next_request(
    tmp_path: Path, engine: resident_probe.ResidentProbe, clip: TranscriptionRequest, cancel: bool
) -> None:
    engine.transcribe(clip)
    worker = engine.proc
    assert worker is not None
    flag = tmp_path / "block"
    flag.touch()
    event = Event()
    timer = Timer(0.1, event.set)
    if cancel:
        timer.start()
    try:
        with pytest.raises(EngineCancelledError if cancel else EngineTimeoutError):
            engine.transcribe_controlled(clip, cancel_event=event, timeout_s=5 if cancel else 0.1)
    finally:
        timer.cancel()
    assert engine.proc is None
    with pytest.raises(ChildProcessError):
        os.waitpid(worker.pid, os.WNOHANG)
    flag.unlink()
    assert engine.transcribe(clip).text == "x"
    assert engine.proc is not worker
