"""NFR-10, FR-32, FR-72: only short Live previews can trade accuracy for startup."""

from __future__ import annotations

import os
from pathlib import Path
from threading import Event

import pytest

from voxmancer.engines.crispasr import CrispAsrEngine
from voxmancer.engines.registry import build_registry
from voxmancer.live.pcm import write_wav
from voxmancer.models import EngineCancelledError, EngineTimeoutError, TranscriptionRequest
from voxmancer.proc import active_pids
from voxmancer.settings import Settings


def _engine(tmp_path: Path, script: str) -> CrispAsrEngine:
    binary = tmp_path / "crispasr"
    binary.write_text(
        '#!/bin/sh\nif [ "$1" = "--version" ]; then echo "version: 1"; exit; fi\n' + script
    )
    binary.chmod(0o700)
    model = tmp_path / "weights.gguf"
    model.touch()
    settings = Settings(engine="crispasr-cli", crispasr_bin=binary, crispasr_model=model)
    engine = build_registry(settings).get()
    assert isinstance(engine, CrispAsrEngine)
    return engine


@pytest.mark.parametrize(
    ("frames", "partial", "fast", "override", "expected"),
    [
        (80_000, True, True, None, "0"),
        (80_001, True, True, None, "unset"),
        (16_000, False, True, None, "unset"),
        (16_000, True, False, None, "unset"),
        (16_000, True, True, "1", "1"),
    ],
)
def test_repack_is_scoped_to_short_live_previews(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    frames: int,
    partial: bool,
    fast: bool,
    override: str | None,
    expected: str,
) -> None:
    monkeypatch.setenv("VOXMANCER_CRISPASR_FAST_PARTIALS", str(fast))
    monkeypatch.delenv("CRISPASR_GGUF_REPACK", raising=False)
    if override is not None:
        monkeypatch.setenv("CRISPASR_GGUF_REPACK", override)
    engine = _engine(
        tmp_path,
        """
while [ "$1" != "-of" ]; do shift; done
printf '{"transcription":[{"text":"%s"}]}' "${CRISPASR_GGUF_REPACK-unset}" > "$2.json"
""",
    )
    path = tmp_path / "internal.wav"
    write_wav(path, b"\x00\x00" * frames)
    result = engine.transcribe(
        TranscriptionRequest(path, engine.model_id, normalized_pcm=True, is_partial=partial)
    )
    assert result.text == expected
    assert os.environ.get("CRISPASR_GGUF_REPACK") == override
    assert engine.last_pid is not None and engine.last_pid not in active_pids()


@pytest.mark.parametrize("cancel", [True, False])
def test_crispasr_reaps_before_returning(tmp_path: Path, cancel: bool) -> None:
    engine = _engine(tmp_path, "exec sleep 30")
    path = tmp_path / "normalized.wav"
    write_wav(path, b"\x00\x00" * 16000)
    token = Event()
    observed = []

    def observe(pid: int) -> None:
        observed.append(pid in active_pids())
        if cancel:
            token.set()
        raise RuntimeError("observer failure")

    engine.on_child_start = observe
    with pytest.raises(EngineCancelledError if cancel else EngineTimeoutError):
        engine.transcribe_controlled(
            TranscriptionRequest(path, engine.model_id, normalized_pcm=True),
            cancel_event=token,
            timeout_s=0.1,
        )
    assert observed == [True]
    assert engine.last_pid is not None and engine.last_pid not in active_pids()
    with pytest.raises(ChildProcessError):
        os.waitpid(engine.last_pid, os.WNOHANG)
