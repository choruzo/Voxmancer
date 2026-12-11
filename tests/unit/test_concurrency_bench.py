"""Unit tests for the M4.4 concurrency harness (tools/bench/concurrency.py).

Only pure helpers are exercised: no server, no engine and no subprocess is
started here. A ``--fake`` smoke run is done manually, not in the unit suite.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

BENCH_DIR = Path(__file__).resolve().parents[2] / "tools" / "bench"
sys.path.insert(0, str(BENCH_DIR))

import concurrency  # noqa: E402


def _record(
    *,
    level: int,
    index: int,
    status: str = "ok",
    wall_s: float | None = 2.0,
    audio_seconds: float | None = 6.0,
    error_code: str | None = None,
) -> dict:
    return concurrency.make_job_record(
        experiment_id="M4-E06",
        run_id="run-test",
        level=level,
        rep=1,
        index=index,
        status=status,
        wall_s=wall_s,
        audio_seconds=audio_seconds,
        error_code=error_code,
    )


# --------------------------------------------------------------------------- #
# Numeric helpers
# --------------------------------------------------------------------------- #


def test_percentile_matches_inclusive_interpolation() -> None:
    assert concurrency.percentile([], 0.5) is None
    assert concurrency.percentile([7.0], 0.99) == 7.0
    assert concurrency.percentile([1.0, 2.0, 3.0], 0.5) == 2.0
    assert concurrency.percentile([0.0, 10.0], 0.95) == pytest.approx(9.5)


def test_parse_levels_sorts_and_deduplicates() -> None:
    assert concurrency.parse_levels("4,1,2,2") == [1, 2, 4]


@pytest.mark.parametrize("raw", ["", "0", "-2", "1,two"])
def test_parse_levels_rejects_invalid_input(raw: str) -> None:
    with pytest.raises(ValueError):
        concurrency.parse_levels(raw)


def test_free_mib_reads_mem_available(tmp_path: Path) -> None:
    proc_root = tmp_path / "proc"
    proc_root.mkdir()
    (proc_root / "meminfo").write_text(
        "MemTotal:       8000000 kB\nMemAvailable:   2097152 kB\n", encoding="utf-8"
    )
    assert concurrency.free_mib(proc_root) == pytest.approx(2048.0)


def test_free_mib_returns_none_when_unreadable(tmp_path: Path) -> None:
    assert concurrency.free_mib(tmp_path / "missing") is None


# --------------------------------------------------------------------------- #
# Safety decisions
# --------------------------------------------------------------------------- #


def test_safety_verdict_passes_when_memory_is_enough() -> None:
    assert concurrency.safety_verdict(4096.0, 512.0, server_alive=True) == (False, None)
    assert concurrency.safety_verdict(None, 512.0, server_alive=True) == (False, None)


def test_safety_verdict_aborts_on_low_memory() -> None:
    assert concurrency.safety_verdict(100.0, 512.0, server_alive=True) == (
        True,
        "low_memory",
    )


def test_safety_verdict_aborts_when_server_died() -> None:
    assert concurrency.safety_verdict(4096.0, 512.0, server_alive=False) == (
        True,
        "server_died",
    )


# --------------------------------------------------------------------------- #
# Environment construction
# --------------------------------------------------------------------------- #


def _env_keys(environment: dict[str, str]) -> set[str]:
    return set(environment)


def test_build_server_env_for_real_engine(tmp_path: Path) -> None:
    environment = concurrency.build_server_env(
        data_dir=tmp_path / "data",
        host="127.0.0.1",
        port=8097,
        level_max=4,
        fake=False,
        binary=tmp_path / "crispasr",
        model=tmp_path / "nano.gguf",
        threads=8,
    )
    assert environment["VOXMANCER_DATA_DIR"] == str(tmp_path / "data")
    assert environment["VOXMANCER_HOST"] == "127.0.0.1"
    assert environment["VOXMANCER_PORT"] == "8097"
    assert environment["VOXMANCER_ENGINE"] == "crispasr-cli"
    assert environment["VOXMANCER_CRISPASR_BIN"] == str(tmp_path / "crispasr")
    assert environment["VOXMANCER_CRISPASR_MODEL"] == str(tmp_path / "nano.gguf")
    assert environment["VOXMANCER_CRISPASR_THREADS"] == "8"
    assert environment["VOXMANCER_CRISPASR_MAX_CONCURRENCY"] == "4"
    assert environment["VOXMANCER_MAX_CONCURRENT_JOBS"] == "4"
    assert environment["VOXMANCER_AUTH_REQUIRED"] == "false"
    assert environment["VOXMANCER_TEST_MODE"] == "true"
    assert "VOXMANCER_ALLOW_FAKE_ENGINE" not in _env_keys(environment)
    # Only VOXMANCER_* keys: nothing that could carry a secret.
    assert all(key.startswith("VOXMANCER_") for key in environment)
    assert all(isinstance(value, str) for value in environment.values())


def test_build_server_env_for_fake_engine(tmp_path: Path) -> None:
    environment = concurrency.build_server_env(
        data_dir=tmp_path / "data",
        host="127.0.0.1",
        port=8097,
        level_max=2,
        fake=True,
        fake_delay_s=0.25,
    )
    assert environment["VOXMANCER_ENGINE"] == "fake"
    assert environment["VOXMANCER_ALLOW_FAKE_ENGINE"] == "true"
    assert environment["VOXMANCER_FAKE_DELAY_S"] == "0.25"
    assert environment["VOXMANCER_MAX_CONCURRENT_JOBS"] == "2"
    assert "VOXMANCER_CRISPASR_BIN" not in _env_keys(environment)


def test_build_server_env_requires_paths_for_real_engine(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        concurrency.build_server_env(
            data_dir=tmp_path / "data",
            host="127.0.0.1",
            port=8097,
            level_max=1,
            fake=False,
        )


# --------------------------------------------------------------------------- #
# Prometheus parsing
# --------------------------------------------------------------------------- #


def test_parse_prometheus_sums_gauges_and_labels() -> None:
    text = """
# HELP voxmancer_inference_in_flight In-flight inferences
voxmancer_inference_in_flight{engine="crispasr-cli",model="nano"} 1.0
voxmancer_inference_in_flight{engine="crispasr-cli",model="2b"} 2.0
voxmancer_jobs_total{status="completed",engine="crispasr-cli",model="nano"} 3.0
voxmancer_jobs_total{status="failed",engine="crispasr-cli",model="nano"} 1.0
voxmancer_jobs_total{status="completed",engine="crispasr-cli",model="2b"} 2.0
"""
    samples = concurrency.parse_prometheus_samples(text)
    assert concurrency.sum_metric(samples, "voxmancer_inference_in_flight") == 3.0
    assert concurrency.sum_metric_by_label(samples, "voxmancer_jobs_total", "status") == {
        "completed": 5.0,
        "failed": 1.0,
    }
    assert concurrency.sum_metric(samples, "missing_metric") is None


# --------------------------------------------------------------------------- #
# Aggregation
# --------------------------------------------------------------------------- #


def test_aggregate_level_computes_throughput_latency_and_peaks() -> None:
    records = [
        _record(level=2, index=0, wall_s=2.0, audio_seconds=6.0),
        _record(level=2, index=1, wall_s=4.0, audio_seconds=6.0),
        _record(
            level=2,
            index=2,
            status="failed",
            wall_s=1.0,
            audio_seconds=None,
            error_code="engine_error",
        ),
    ]
    samples = [
        {
            "api_rss_bytes": 100,
            "inference_rss_bytes": 300,
            "memory_available_bytes": 4 * 1024 * 1024 * 1024,
            "queue_depth": 0,
            "inference_in_flight": 1.0,
            "cpu_utilization": 0.5,
            "jobs_by_status": {"completed": 1},
        },
        {
            "api_rss_bytes": 200,
            "inference_rss_bytes": None,
            "memory_available_bytes": 2 * 1024 * 1024 * 1024,
            "queue_depth": 2,
            "inference_in_flight": 2.0,
            "cpu_utilization": 0.9,
            "jobs_by_status": {"completed": 2},
        },
    ]
    summary = concurrency.aggregate_level(
        level=2,
        rep=1,
        records=records,
        samples=samples,
        health_ms=[10.0, 20.0, 30.0],
        server_env={"VOXMANCER_ENGINE": "fake"},
        min_free_mib=512.0,
    )
    assert summary["jobs"] == 3
    assert summary["jobs_ok"] == 2
    assert summary["errors"] == 1
    assert summary["failure_codes"] == {"engine_error": 1}
    assert summary["audio_seconds"] == 12.0
    assert summary["burst_wall_s"] == 4.0
    assert summary["throughput_audio_s_per_wall_s"] == 3.0
    assert summary["latency_s"] == {"p50": 3.0, "p95": 3.9, "p99": 3.98}
    assert summary["health_ms"]["n"] == 3
    assert summary["health_ms"]["p50"] == 20.0
    assert summary["resources"]["peak_api_rss_bytes"] == 200
    assert summary["resources"]["peak_inference_rss_bytes"] == 300
    assert summary["resources"]["peak_inference_in_flight"] == 2.0
    assert summary["resources"]["max_queue_depth"] == 2
    assert summary["resources"]["jobs_total_by_status"] == {"completed": 2}
    assert summary["min_free_mib_observed"] == 2048.0
    assert summary["safety_breached"] is False
    assert summary["aborted"] is False
    assert summary["server_env"] == {"VOXMANCER_ENGINE": "fake"}


def test_aggregate_level_records_abort_and_low_memory() -> None:
    summary = concurrency.aggregate_level(
        level=4,
        rep=2,
        records=[],
        samples=[{"memory_available_bytes": 64 * 1024 * 1024}],
        health_ms=[],
        server_env={},
        min_free_mib=512.0,
        abort_reason="low_memory",
    )
    assert summary["aborted"] is True
    assert summary["abort_reason"] == "low_memory"
    assert summary["safety_breached"] is True
    assert summary["min_free_mib_observed"] == 64.0
    assert summary["latency_s"]["p50"] is None
    assert summary["throughput_audio_s_per_wall_s"] is None


def test_make_job_record_marks_failures() -> None:
    record = concurrency.make_job_record(
        experiment_id="M4-E06",
        run_id="run-test",
        level=1,
        rep=1,
        index=0,
        status="failed",
        error_code="http_429",
        error_reason="queue full",
        http_status=429,
    )
    assert record["status"] == "failed"
    assert record["error_code"] == "http_429"
    assert record["http_status"] == 429
    assert record["wall_s"] is None
    assert record["submit_s"] is None


def test_saturation_level_detects_plateau_and_growth() -> None:
    def level_summary(level: int, throughput: float) -> dict:
        return {"level": level, "throughput_audio_s_per_wall_s": throughput}

    assert (
        concurrency.saturation_level(
            [level_summary(1, 4.0), level_summary(2, 8.0), level_summary(4, 12.0)]
        )
        is None
    )
    assert (
        concurrency.saturation_level(
            [level_summary(1, 4.0), level_summary(2, 4.1), level_summary(4, 8.0)]
        )
        == 2
    )
    assert concurrency.saturation_level([level_summary(1, 4.0)]) is None
    assert concurrency.saturation_level([]) is None


def test_summarize_aggregates_levels_and_reports_saturation() -> None:
    cfg = concurrency.RunConfig(audio=Path("/tmp/audio.wav"), levels=[1, 2], run_id="run-test")
    levels = [
        {
            "level": 1,
            "jobs": 2,
            "aborted": False,
            "throughput_audio_s_per_wall_s": 4.0,
            "resources": {
                "peak_api_rss_bytes": 100,
                "peak_inference_rss_bytes": 400,
                "peak_inference_in_flight": 1.0,
                "min_memory_available_bytes": 3 * 1024 * 1024 * 1024,
            },
        },
        {
            "level": 2,
            "jobs": 2,
            "aborted": True,
            "throughput_audio_s_per_wall_s": 4.0,
            "resources": {
                "peak_api_rss_bytes": 200,
                "peak_inference_rss_bytes": 800,
                "peak_inference_in_flight": 2.0,
                "min_memory_available_bytes": 2 * 1024 * 1024 * 1024,
            },
        },
    ]
    records = [
        _record(level=1, index=0),
        _record(level=2, index=0),
        _record(level=2, index=1, status="failed", error_code="cancelled"),
    ]
    overall = concurrency.summarize(cfg, levels=levels, records=records)
    assert overall["experiment_id"] == "M4-E06"
    assert overall["levels_measured"] == [1, 2]
    assert overall["levels_aborted"] == [2]
    assert overall["jobs"] == 3
    assert overall["jobs_ok"] == 2
    assert overall["errors"] == 1
    assert overall["failure_codes"] == {"cancelled": 1}
    assert overall["audio_seconds"] == 12.0
    assert overall["peak_api_rss_bytes"] == 200
    assert overall["peak_inference_rss_bytes"] == 800
    assert overall["peak_inference_in_flight"] == 2.0
    assert overall["min_free_mib_observed"] == 2048.0
    assert overall["saturation"]["level"] == 2


# --------------------------------------------------------------------------- #
# Manifest and fingerprint honesty
# --------------------------------------------------------------------------- #


def test_manifest_labels_fake_runs() -> None:
    cfg = concurrency.RunConfig(
        audio=Path("/tmp/audio.wav"),
        levels=[1, 2],
        run_id="run-test",
        fake=True,
        experiment_id="M4-E06",
    )
    manifest = concurrency.build_manifest(
        cfg,
        audio_sha="a" * 64,
        audio_duration=3.0,
        server_env={"VOXMANCER_ENGINE": "fake"},
        created_at="2026-12-10T00:00:00+00:00",
        argv=["concurrency.py"],
    )
    assert manifest["fake"] is True
    assert "FAKE ENGINE" in manifest["notes"]
    assert manifest["server_env"] == {"VOXMANCER_ENGINE": "fake"}
    assert manifest["variables"]["concurrency_max"] == 2
    assert manifest["controls"]["min_free_mib"] == 1024.0


def test_fingerprint_never_invents_gpu_availability() -> None:
    cfg = concurrency.RunConfig(
        audio=Path("/tmp/audio.wav"),
        levels=[1],
        run_id="run-test",
        fake=True,
    )
    fingerprint = concurrency.build_fingerprint(
        cfg,
        audio_sha="a" * 64,
        audio_duration=3.0,
        engine_id="fake",
        engine_version="fake",
        server_env={"VOXMANCER_ENGINE": "fake"},
        created_at="2026-12-10T00:00:00+00:00",
        argv=["concurrency.py"],
    )
    gpu_entries = fingerprint["gpu"]
    assert isinstance(gpu_entries, list) and gpu_entries
    assert all(isinstance(entry["available"], bool) for entry in gpu_entries)
    assert fingerprint["model"]["sha256"] is None
    assert fingerprint["engine"]["max_concurrency"] == 1
