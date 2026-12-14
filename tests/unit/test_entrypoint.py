from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize("engine", ["crispasr-cli", "crispasr-server"])
def test_entrypoint_does_not_execute_an_unverified_binary(tmp_path: Path, engine: str) -> None:
    script = Path(__file__).resolve().parents[2] / "deploy" / "docker" / "entrypoint.sh"
    marker = tmp_path / "executed"
    fake = tmp_path / "crispasr"
    fake.write_text(
        '#!/bin/sh\n: > "$MARKER"\necho "crispasr version: 0.8.57"\n',
        encoding="utf-8",
    )
    fake.chmod(0o755)
    model = tmp_path / "model.gguf"
    model.write_bytes(b"model")
    env = {
        **os.environ,
        "MARKER": str(marker),
        "VOXMANCER_ENGINE": engine,
        "VOXMANCER_CRISPASR_BIN": str(fake),
        "VOXMANCER_CRISPASR_MODEL": str(model),
        "VOXMANCER_CRISPASR_SHA256": "0" * 64,
    }
    result = subprocess.run(
        ["/bin/sh", str(script)], env=env, capture_output=True, text=True, check=False
    )
    assert result.returncode == 65
    assert not marker.exists()
    assert "hash mismatch" in result.stderr
