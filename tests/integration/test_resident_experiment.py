"""ADR 0015, NFR-04 and FR-32: opt-in real CPU checks on synthetic M7 speech."""

from __future__ import annotations

import os
import subprocess
import sys
import time
import wave
from collections.abc import Iterator
from pathlib import Path
from threading import Event, Timer

import pytest

from voxmancer.engines.crispasr import CrispAsrEngine
from voxmancer.engines.resident import CrispAsrServer
from voxmancer.models import EngineCancelledError, EngineTimeoutError, TranscriptionRequest
from voxmancer.settings import Settings

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "bench"))

from resident_probe import ResidentProbe  # noqa: E402
from short_latency import MODEL, verified  # noqa: E402

pytestmark = pytest.mark.integration


@pytest.fixture
def fixtures() -> Path:
    validation = os.getenv("VOXMANCER_TEST_M7_VALIDATION")
    if not validation:
        pytest.skip("set VOXMANCER_TEST_M7_VALIDATION to use the M7 fixtures")
    return Path(validation).resolve() / "fixtures"


Engine = ResidentProbe | CrispAsrServer


def _process(engine: Engine) -> subprocess.Popen[bytes] | None:
    if isinstance(engine, ResidentProbe):
        return engine.proc
    return engine._workers[0].proc


@pytest.fixture(params=[ResidentProbe, CrispAsrServer], ids=["prototype", "managed"])
def resident(
    request: pytest.FixtureRequest, fixtures: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Engine]:
    root = fixtures.parent
    binary = verified(root / "engines/crispasr-linux-x86_64/crispasr", "crispasr-0.8.57")
    model = verified(root / "models/asr/cohere-transcribe-2-nano-q4_k.gguf", MODEL + "-q4_k")
    monkeypatch.setenv("OMP_NUM_THREADS", "4")
    monkeypatch.delenv("CRISPASR_GGUF_REPACK", raising=False)
    cfg = Settings(
        test_mode=True,
        data_dir=tmp_path,
        crispasr_threads=4,
        max_concurrent_inference=1,
        crispasr_max_concurrency=1,
        crispasr_bin=binary,
        crispasr_model=model,
        crispasr_sha256=None,
    )
    engine: Engine = request.param(cfg)
    try:
        yield engine
    finally:
        engine.close()


def test_resident_parity_across_short_inputs(
    resident: Engine, fixtures: Path, tmp_path: Path
) -> None:
    cli = CrispAsrEngine(binary=resident.binary, model_path=resident.model_path)
    path = tmp_path / "short.wav"
    request = TranscriptionRequest(path, MODEL, language="es", normalized_pcm=True)
    differences = []
    worker = None
    with wave.open(str(fixtures / "es-300s.wav"), "rb") as source:
        for i in range(30):
            with wave.open(str(path), "wb") as target:
                target.setparams(source.getparams())
                source.setpos(16000 * 9 * i)
                target.writeframes(source.readframes(16000 * (1, 3, 5)[i % 3]))
            reference = cli.transcribe(request)
            result = resident.transcribe(request)
            if worker is None:
                worker = _process(resident)
            assert worker is not None and _process(resident) is worker
            if result.text != reference.text or result.segments != reference.segments:
                differences.append(i)
    assert differences == []


@pytest.mark.parametrize("cancel", [True, False])
def test_interrupt_and_reload_resident_worker(
    resident: Engine, fixtures: Path, cancel: bool
) -> None:
    short = TranscriptionRequest(
        fixtures / "es-005s.wav", MODEL, language="es", normalized_pcm=True
    )
    long = TranscriptionRequest(fixtures / "es-030s.wav", MODEL, language="es", normalized_pcm=True)
    reference = resident.transcribe(short)
    worker = _process(resident)
    assert worker is not None
    event = Event()
    timer = Timer(0.15, event.set)
    if cancel:
        timer.start()
    start = time.monotonic()
    try:
        with pytest.raises(EngineCancelledError if cancel else EngineTimeoutError):
            resident.transcribe_controlled(
                long, cancel_event=event, timeout_s=10 if cancel else 0.15
            )
    finally:
        timer.cancel()
    assert time.monotonic() - start < 2
    assert worker.returncode is not None and _process(resident) is None
    with pytest.raises(ChildProcessError):
        os.waitpid(worker.pid, os.WNOHANG)
    recovered = resident.transcribe(short)
    assert _process(resident) is not worker
    assert recovered.segments == reference.segments


def test_real_idle_change_and_isolation(fixtures: Path, tmp_path: Path) -> None:
    """FR-32. One cancellation must not kill the other in-flight decode."""
    from concurrent.futures import ThreadPoolExecutor

    from voxmancer.proc import active_pids
    from voxmancer.settings import ResidentPreference

    root = fixtures.parent
    binary = verified(root / "engines/crispasr-linux-x86_64/crispasr", "crispasr-0.8.57")
    model = verified(root / "models/asr/cohere-transcribe-2-nano-q4_k.gguf", MODEL + "-q4_k")
    cfg = Settings(
        data_dir=tmp_path,
        crispasr_bin=binary,
        crispasr_model=model,
        crispasr_threads=4,
        crispasr_max_concurrency=2,
        max_concurrent_inference=2,
        crispasr_idle_timeout_s=60,
        crispasr_sha256=None,
    )
    server = CrispAsrServer(cfg)
    short = TranscriptionRequest(
        fixtures / "es-005s.wav", MODEL, language="es", normalized_pcm=True
    )
    long = TranscriptionRequest(fixtures / "es-030s.wav", MODEL, language="es", normalized_pcm=True)
    cancel = Event()
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            warm = list(pool.map(server.transcribe, [short, short]))
            assert warm[0].segments == warm[1].segments and len(active_pids()) == 2
            victim = pool.submit(
                server.transcribe_controlled, long, cancel_event=cancel, timeout_s=30
            )
            other = pool.submit(server.transcribe, long)
            time.sleep(0.25)
            assert not victim.done() and not other.done()
            cancel.set()
            with pytest.raises(EngineCancelledError):
                victim.result(timeout=2)
            assert len(active_pids()) == 1
            server.idle_timeout.save(ResidentPreference(idle_timeout_s=1))
            assert other.result(timeout=30).text
            deadline = time.monotonic() + 4
            while active_pids() and time.monotonic() < deadline:
                time.sleep(0.05)
            assert not active_pids()
            assert server.transcribe(short).segments == warm[0].segments
    finally:
        server.close()
    assert not active_pids()


def test_server_language_and_clean_mode_parity(fixtures: Path, tmp_path: Path) -> None:
    root = fixtures.parent
    binary = verified(root / "engines/crispasr-linux-x86_64/crispasr", "crispasr-0.8.57")
    model = verified(root / "models/asr/cohere-transcribe-2-nano-q4_k.gguf", MODEL + "-q4_k")
    cfg = Settings(
        data_dir=tmp_path,
        crispasr_bin=binary,
        crispasr_model=model,
        crispasr_threads=4,
        crispasr_max_concurrency=1,
        crispasr_sha256=None,
    )
    cli = CrispAsrEngine(binary=binary, model_path=model)
    server = CrispAsrServer(cfg)
    try:
        for name, language, mode in [
            ("es-005s.wav", None, "verbatim"),
            ("en-030s.wav", "en", "verbatim"),
            ("es-005s.wav", "es", "clean"),
        ]:
            request = TranscriptionRequest(
                fixtures / name, MODEL, language=language, transcript_mode=mode, normalized_pcm=True
            )
            ref = cli.transcribe(request)
            result = server.transcribe(request)
            assert result.segments == ref.segments and result.warnings == ref.warnings
            assert server.loaded_workers == int(mode == "verbatim")
    finally:
        server.close()
