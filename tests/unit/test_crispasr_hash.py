"""M7-R19: the CrispASR binary is verified before any execution."""

from __future__ import annotations

import hashlib
import stat
import wave
from pathlib import Path

import pytest

from voxmancer.engines.crispasr import CrispAsrEngine
from voxmancer.models import EngineUnavailableError, TranscriptionRequest


def _fake_binary(tmp_path: Path) -> tuple[Path, Path]:
    marker = tmp_path / "executed"
    binary = tmp_path / "crispasr"
    binary.write_text(
        f"#!/bin/sh\necho ran >> {marker}\necho 'version : 9.9.9'\n",
        encoding="utf-8",
    )
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
    return binary, marker


def _wav(tmp_path: Path) -> Path:
    path = tmp_path / "clip.wav"
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x00" * 1600)
    return path


def test_version_is_not_executed_when_the_hash_mismatches(tmp_path: Path) -> None:
    binary, marker = _fake_binary(tmp_path)
    model = tmp_path / "model.gguf"
    model.write_bytes(b"weights")
    engine = CrispAsrEngine(binary=binary, model_path=model, binary_sha256="0" * 64)
    with pytest.raises(EngineUnavailableError, match="hash mismatch"):
        engine.version()
    assert not marker.exists()


def test_transcription_is_not_started_when_the_hash_mismatches(tmp_path: Path) -> None:
    binary, marker = _fake_binary(tmp_path)
    model = tmp_path / "model.gguf"
    model.write_bytes(b"weights")
    engine = CrispAsrEngine(binary=binary, model_path=model, binary_sha256="0" * 64)
    with pytest.raises(EngineUnavailableError, match="hash mismatch"):
        engine.transcribe(TranscriptionRequest(audio_path=_wav(tmp_path), model="m"))
    assert not marker.exists()


def test_matching_hash_allows_version_execution(tmp_path: Path) -> None:
    binary, marker = _fake_binary(tmp_path)
    model = tmp_path / "model.gguf"
    model.write_bytes(b"weights")
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    engine = CrispAsrEngine(binary=binary, model_path=model, binary_sha256=digest)
    assert engine.version() == "9.9.9"
    assert marker.exists()
