"""Integration test against a real CrispASR binary and GGUF model.

Skipped unless the environment points at real artifacts:

  VOXMANCER_TEST_CRISPASR_BIN=/path/to/crispasr
  VOXMANCER_TEST_GGUF=/path/to/cohere-transcribe-2-nano-q8_0.gguf
  VOXMANCER_TEST_AUDIO=/path/to/spanish.wav

This is deliberately not run in CI: it needs a model download and CPU time.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from voxmancer.engines.crispasr import CrispAsrEngine
from voxmancer.models import TranscriptionRequest
from voxmancer.transcripts.validate import validate_result

pytestmark = pytest.mark.integration


def _paths() -> tuple[Path, Path, Path] | None:
    binary = os.environ.get("VOXMANCER_TEST_CRISPASR_BIN")
    model = os.environ.get("VOXMANCER_TEST_GGUF")
    audio = os.environ.get("VOXMANCER_TEST_AUDIO")
    if not (binary and model and audio):
        return None
    return Path(binary), Path(model), Path(audio)


@pytest.mark.skipif(_paths() is None, reason="real CrispASR artifacts not configured")
def test_crispasr_transcribes_a_real_file() -> None:
    binary, model, audio = _paths()  # type: ignore[misc]
    engine = CrispAsrEngine(binary=binary, model_path=model, threads=4)
    result = engine.transcribe(
        TranscriptionRequest(audio_path=audio, model=engine.model_id, language="es")
    )
    validate_result(result)

    assert result.text.strip()
    assert result.segments
    assert result.word_timestamps.supported
    assert result.word_timestamps.resolution_ms == 10
    assert result.engine.id == "crispasr-cli"
    assert result.engine.version != "unknown"


@pytest.mark.skipif(_paths() is None, reason="real CrispASR artifacts not configured")
def test_crispasr_is_deterministic_for_greedy_decoding() -> None:
    binary, model, audio = _paths()  # type: ignore[misc]
    engine = CrispAsrEngine(binary=binary, model_path=model, threads=4)
    request = TranscriptionRequest(audio_path=audio, model=engine.model_id, language="es")
    first = engine.transcribe(request)
    second = engine.transcribe(request)
    assert first.text == second.text


@pytest.mark.skipif(_paths() is None, reason="real CrispASR artifacts not configured")
def test_app_process_opens_no_sockets(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC-08: the application process itself must not open outbound sockets.

    The engine is a child process with no network use. The HTTP adapters arrive
    in M2 and will be tested against a local fake server separately.
    """
    import socket

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("the Voxmancer process opened a socket during transcription")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)

    binary, model, audio = _paths()  # type: ignore[misc]
    engine = CrispAsrEngine(binary=binary, model_path=model, threads=4)
    result = engine.transcribe(
        TranscriptionRequest(audio_path=audio, model=engine.model_id, language="es")
    )
    assert result.text
