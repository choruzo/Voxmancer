"""M4-E01: real-engine observability smoke test.

Skipped unless the same artifacts as the CrispASR integration tests are set:

  VOXMANCER_TEST_CRISPASR_BIN=/path/to/crispasr
  VOXMANCER_TEST_GGUF=/path/to/cohere-transcribe-2-nano-q8_0.gguf
  VOXMANCER_TEST_AUDIO=/path/to/spanish.wav
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.helpers import wait_for_status
from voxmancer.api.app import create_app
from voxmancer.settings import Settings

pytestmark = pytest.mark.integration


def _paths() -> tuple[Path, Path, Path] | None:
    binary = os.environ.get("VOXMANCER_TEST_CRISPASR_BIN")
    model = os.environ.get("VOXMANCER_TEST_GGUF")
    audio = os.environ.get("VOXMANCER_TEST_AUDIO")
    if not (binary and model and audio):
        return None
    return Path(binary), Path(model), Path(audio)


def _metric(text: str, name: str) -> float | None:
    match = re.search(rf"^{re.escape(name)}(?:\{{[^}}]*\}})? (\S+)$", text, re.MULTILINE)
    return float(match.group(1)) if match else None


@pytest.mark.skipif(_paths() is None, reason="real CrispASR artifacts not configured")
def test_real_job_exposes_system_and_inference_metrics(tmp_path: Path) -> None:
    binary, model, audio = _paths()  # type: ignore[misc]
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="crispasr-cli",
        test_mode=True,
        host="127.0.0.1",
        auth_required=False,
        crispasr_bin=binary,
        crispasr_model=model,
        crispasr_threads=4,
    )
    with TestClient(create_app(settings)) as client:
        created = client.post(
            "/api/v1/jobs",
            files={"file": (audio.name, audio.read_bytes(), "audio/wav")},
            data={"language": "es"},
        )
        assert created.status_code == 202, created.text
        job_id = created.json()["id"]
        final = wait_for_status(client, job_id, {"completed", "failed"}, timeout_s=120)
        assert final["status"] == "completed", final

        metrics = client.get("/metrics").text
        system = client.get("/api/v1/system").json()
        stats = client.get("/api/v1/stats").json()

    assert _metric(metrics, "voxmancer_job_phase_seconds_count") is not None
    for phase in ("queue", "preprocess", "engine", "postprocess"):
        assert re.search(
            rf'^voxmancer_job_phase_seconds_count\{{[^}}]*phase="{phase}"',
            metrics,
            re.MULTILINE,
        ), phase
    engine_seconds = _metric(metrics, "voxmancer_engine_seconds_total")
    assert engine_seconds is not None and engine_seconds > 0
    weighted = _metric(metrics, "voxmancer_rtf_weighted_ratio")
    assert weighted is not None and weighted > 0
    assert 'voxmancer_metric_available{metric="gpu"} 0.0' in metrics
    gpu_line = re.search(r"^voxmancer_gpu_available\{[^}]*\} 0\.0$", metrics, re.MULTILINE)
    assert gpu_line is not None, metrics

    resources = system["resources"]
    assert resources["available"]["memory"] is True
    assert resources["memory"]["total_bytes"] > 0
    assert resources["disk"]["data_dir_bytes"]["total"] > 0
    assert resources["gpu"]
    assert resources["gpu"][0]["available"] is False
    assert resources["gpu"][0]["metrics"] is None
    assert system["metrics"]["prometheus"] == "/metrics"

    assert stats["weighted_rtf"] is not None and stats["weighted_rtf"] > 0
    assert stats["inference_seconds"] > 0
    assert stats["audio_seconds"] > 0
