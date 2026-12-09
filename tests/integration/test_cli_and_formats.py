"""M1 acceptance tests for the CLI and input formats.

Skipped unless real artifacts are configured (see test_crispasr_cli.py).
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from voxmancer.cli import main
from voxmancer.engines.crispasr import CrispAsrEngine
from voxmancer.models import TranscriptionRequest

pytestmark = pytest.mark.integration


def _paths() -> tuple[Path, Path, Path] | None:
    binary = os.environ.get("VOXMANCER_TEST_CRISPASR_BIN")
    model = os.environ.get("VOXMANCER_TEST_GGUF")
    audio = os.environ.get("VOXMANCER_TEST_AUDIO")
    if not (binary and model and audio):
        return None
    return Path(binary), Path(model), Path(audio)


@pytest.mark.skipif(_paths() is None, reason="real CrispASR artifacts not configured")
def test_cli_writes_valid_json(tmp_path: Path) -> None:
    binary, model, audio = _paths()  # type: ignore[misc]
    out = tmp_path / "result.json"
    code = main(
        [
            "transcribe",
            "--binary",
            str(binary),
            "--model",
            str(model),
            "--audio",
            str(audio),
            "--language",
            "es",
            "--format",
            "json",
            "--out",
            str(out),
        ]
    )
    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["text"].strip()
    assert payload["segments"]
    assert payload["engine"]["id"] == "crispasr-cli"


@pytest.mark.skipif(_paths() is None, reason="real CrispASR artifacts not configured")
@pytest.mark.parametrize("suffix,codec", [("mp3", "libmp3lame"), ("m4a", "aac")])
def test_formats_are_normalized_within_50ms(tmp_path: Path, suffix: str, codec: str) -> None:
    binary, model, audio = _paths()  # type: ignore[misc]
    converted = tmp_path / f"input.{suffix}"
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(audio),
            "-c:a",
            codec,
            str(converted),
        ],
        check=True,
    )

    from voxmancer.audio.probe import probe

    original = probe(audio)
    engine = CrispAsrEngine(binary=binary, model_path=model, threads=4)
    result = engine.transcribe(
        TranscriptionRequest(audio_path=converted, model=engine.model_id, language="es")
    )
    assert abs(result.duration_s - original.duration_s) <= 0.05
    assert result.text.strip()
    assert result.segments
