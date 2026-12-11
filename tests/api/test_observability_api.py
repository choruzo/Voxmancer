from __future__ import annotations

import math
import re
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.helpers import wait_for_status, wav_bytes
from voxmancer import metrics
from voxmancer.api.app import create_app
from voxmancer.settings import Settings


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "data_dir": tmp_path / "data",
        "engine": "fake",
        "allow_fake_engine": True,
        "test_mode": True,
        "host": "127.0.0.1",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def _submit(client: TestClient) -> str:
    response = client.post(
        "/api/v1/jobs",
        files={"file": ("clip.wav", wav_bytes(), "audio/wav")},
        data={"language": "es"},
    )
    assert response.status_code == 202, response.text
    return str(response.json()["id"])


def _completed(client: TestClient) -> str:
    job_id = _submit(client)
    wait_for_status(client, job_id, {"completed"})
    return job_id


def _metric_value(text: str, name: str, labels: str) -> float:
    suffix = f"{{{labels}}}" if labels else ""
    pattern = rf"^{re.escape(name + suffix)} (\S+)$"
    match = re.search(pattern, text, re.MULTILINE)
    assert match is not None, f"{name}{suffix} not found"
    return float(match.group(1))


def test_metrics_include_system_and_inference_families(tmp_path: Path) -> None:
    with TestClient(create_app(_settings(tmp_path))) as client:
        _completed(client)
        response = client.get("/metrics")
        assert response.status_code == 200
        text = response.text

    expected = [
        "voxmancer_system_cpu_utilization_ratio",
        "voxmancer_process_resident_memory_bytes",
        "voxmancer_inference_resident_memory_bytes",
        "voxmancer_system_memory_available_bytes",
        "voxmancer_system_memory_total_bytes",
        "voxmancer_disk_utilization_ratio",
        "voxmancer_data_dir_bytes",
        "voxmancer_energy_joules",
        "voxmancer_metric_available",
        "voxmancer_gpu_available",
        "voxmancer_job_phase_seconds",
        "voxmancer_rtfx",
        "voxmancer_inference_in_flight",
        "voxmancer_jobs_cancelled_total",
        "voxmancer_job_timeouts_total",
        "voxmancer_engine_seconds_total",
        "voxmancer_rtf_weighted_ratio",
    ]
    for name in expected:
        assert name in text, name

    for phase in ("queue", "preprocess", "engine", "postprocess"):
        assert re.search(
            rf'^voxmancer_job_phase_seconds_count\{{[^}}]*phase="{phase}"',
            text,
            re.MULTILINE,
        ), phase
    assert 'voxmancer_data_dir_bytes{kind="total"}' in text
    assert 'voxmancer_metric_available{metric="gpu"} 0.0' in text


def test_metrics_samples_system_gauges(tmp_path: Path) -> None:
    with TestClient(create_app(_settings(tmp_path))) as client:
        # Two scrapes so CPU can compute a delta; the first one is unavailable.
        client.get("/metrics")
        time.sleep(0.02)
        text = client.get("/metrics").text

    cpu = _metric_value(text, "voxmancer_system_cpu_utilization_ratio", "")
    assert not math.isnan(cpu)
    assert 0.0 <= cpu <= 1.0
    assert _metric_value(text, "voxmancer_system_memory_total_bytes", "") > 0
    assert _metric_value(text, "voxmancer_process_resident_memory_bytes", "") > 0
    assert _metric_value(text, "voxmancer_disk_utilization_ratio", 'path="data"') >= 0
    assert _metric_value(text, "voxmancer_data_dir_bytes", 'kind="total"') >= 0
    assert _metric_value(text, "voxmancer_metric_available", 'metric="memory"') == 1.0


def test_system_exposes_resources_and_availability(tmp_path: Path) -> None:
    with TestClient(create_app(_settings(tmp_path))) as client:
        response = client.get("/api/v1/system")
        assert response.status_code == 200
        payload = response.json()

    # Pre-existing fields are preserved.
    for key in (
        "version",
        "host",
        "auth_required",
        "engines",
        "queue_depth",
        "limits",
        "retention",
    ):
        assert key in payload

    resources = payload["resources"]
    assert set(resources["available"]) == {
        "cpu",
        "memory",
        "disk",
        "temperature",
        "energy",
        "inference_rss",
        "pipeline_rss",
        "ffmpeg_rss",
        "gpu",
    }
    assert resources["available"]["gpu"] is False
    assert resources["unavailable_reason"].get("gpu") in {
        "no_device",
        "not_configured",
        "no_permission",
    }
    assert isinstance(resources["gpu"], list)
    if resources["gpu"]:
        assert resources["gpu"][0]["available"] is False
        assert resources["gpu"][0]["metrics"] is None
    assert resources["memory"]["total_bytes"] is not None
    assert resources["memory"]["total_bytes"] > 0
    assert resources["process_rss_bytes"] is not None
    assert resources["disk"]["data_dir_bytes"]["total"] >= 0
    assert resources["energy_joules"] is None or resources["energy_joules"] >= 0

    assert payload["metrics"]["prometheus"] == "/metrics"
    assert payload["metrics"]["availability"]["gpu"] is False


def test_stats_weighted_rtf_differs_from_the_mean(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        first = _completed(client)
        second = _completed(client)

        with sqlite3.connect(settings.data_dir / "voxmancer.db") as db:
            db.execute(
                "UPDATE jobs SET rtf=?, audio_duration_s=? WHERE id=?",
                (0.5, 100.0, first),
            )
            db.execute(
                "UPDATE jobs SET rtf=?, audio_duration_s=? WHERE id=?",
                (2.0, 10.0, second),
            )
            db.commit()

        stats = client.get("/api/v1/stats").json()

    # arithmetic mean of (0.5, 2.0) is 1.25; duration-weighted is 70/110.
    assert stats["average_rtf"] == pytest.approx(1.25)
    assert stats["weighted_rtf"] == pytest.approx(70.0 / 110.0)
    assert stats["inference_seconds"] == pytest.approx(70.0)


def test_cancelled_jobs_increment_the_cancelled_counter(tmp_path: Path) -> None:
    settings = _settings(tmp_path, fake_delay_s=5.0)
    with TestClient(create_app(settings)) as client:
        job_id = _submit(client)
        wait_for_status(client, job_id, {"running"})
        assert client.post(f"/api/v1/jobs/{job_id}/cancel").status_code == 202
        wait_for_status(client, job_id, {"cancelled"})
        text = client.get("/metrics").text

    value = _metric_value(
        text, "voxmancer_jobs_cancelled_total", 'engine="fake",model="fake-model"'
    )
    assert value >= 1.0


def test_engine_timeouts_increment_the_timeout_counter(tmp_path: Path) -> None:
    settings = _settings(tmp_path, fake_delay_s=1.0, inference_timeout_s=0.05)
    with TestClient(create_app(settings)) as client:
        job_id = _submit(client)
        final = wait_for_status(client, job_id, {"failed"})
        assert final["error_code"] == "engine_timeout"
        text = client.get("/metrics").text

    value = _metric_value(text, "voxmancer_job_timeouts_total", 'engine="fake",model="fake-model"')
    assert value >= 1.0


@pytest.mark.parametrize(
    "metric",
    [
        metrics.JOB_PHASE_SECONDS,
        metrics.RTFX,
        metrics.INFERENCE_IN_FLIGHT,
        metrics.JOBS_CANCELLED,
        metrics.JOB_TIMEOUTS,
        metrics.ENGINE_SECONDS_TOTAL,
        metrics.RTF_WEIGHTED,
        metrics.DATA_DIR_BYTES,
        metrics.METRIC_AVAILABLE,
        metrics.SYSTEM_TEMPERATURE,
    ],
)
def test_new_metrics_have_low_cardinality_labels(metric: object) -> None:
    labelnames = set(metric._labelnames)  # type: ignore[attr-defined]
    allowed = {"phase", "engine", "model", "kind", "metric", "sensor", "vendor", "device"}
    assert labelnames <= allowed
    forbidden = {"job_id", "job", "filename", "file", "user", "text", "path"}
    assert not labelnames & forbidden


def test_queue_depth_includes_jobs_waiting_for_the_engine_semaphore(tmp_path: Path) -> None:
    settings = _settings(tmp_path, fake_delay_s=1.5, max_concurrent_jobs=2)
    with TestClient(create_app(settings)) as client:
        first = _submit(client)
        second = _submit(client)
        wait_for_status(client, first, {"running"})
        text = client.get("/metrics").text
        wait_for_status(client, second, {"completed", "cancelled", "failed"}, timeout_s=10)

    assert re.search(r"^voxmancer_queue_depth ([1-9][0-9]*\.0)$", text, re.MULTILINE), text
