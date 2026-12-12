"""Unit tests for the M4.8 soak harness (tools/bench/soak.py).

Only pure helpers are exercised here: no server, no engine and no subprocess is
started. A ``--fake`` end-to-end smoke is optional and opt-in via
``VOXMANCER_SOAK_SMOKE=1`` because it starts a real uvicorn server; it is
skipped by default so the unit gate stays fast and deterministic.
"""

from __future__ import annotations

import json
import os
import sys
import wave
from pathlib import Path

import pytest

BENCH_DIR = Path(__file__).resolve().parents[2] / "tools" / "bench"
sys.path.insert(0, str(BENCH_DIR))

import soak  # noqa: E402

# --------------------------------------------------------------------------- #
# Numeric helpers
# --------------------------------------------------------------------------- #


def test_least_squares_slope_on_a_perfect_line() -> None:
    # 40 bytes per 120 s -> 20 bytes per minute.
    assert soak.least_squares_slope([0.0, 60.0, 120.0], [10.0, 30.0, 50.0]) == pytest.approx(1 / 3)
    assert soak.least_squares_slope([0, 60, 120], [100, 200, 300]) * 60 == pytest.approx(100.0)


def test_least_squares_slope_is_undefined_without_variance() -> None:
    assert soak.least_squares_slope([], []) is None
    assert soak.least_squares_slope([1.0], [5.0]) is None
    assert soak.least_squares_slope([2.0, 2.0, 2.0], [1.0, 2.0, 3.0]) is None
    assert soak.least_squares_slope([0.0, 1.0], [1.0]) is None


def test_trend_per_minute_ignores_missing_points() -> None:
    samples = [
        {"t_s": 0.0, "api_rss_bytes": 1000.0},
        {"t_s": 60.0, "api_rss_bytes": None},
        {"t_s": 120.0, "api_rss_bytes": 3000.0},
    ]
    # Over 120 s the line rises 2000 B -> 1000 B/min.
    assert soak.trend_per_minute(samples, "api_rss_bytes") == pytest.approx(1000.0)
    assert soak.trend_per_minute(samples, "missing") is None


def test_series_stats_reports_bounds_and_ignores_missing() -> None:
    stats = soak.series_stats([None, 5.0, 2.0, None, 9.0])
    assert stats == {"n": 3, "first": 5.0, "last": 9.0, "min": 2.0, "max": 9.0}
    assert soak.series_stats([None, None]) == {
        "n": 0,
        "first": None,
        "last": None,
        "min": None,
        "max": None,
    }


def test_aggregate_resources_and_slopes() -> None:
    samples = [
        {"t_s": 0.0, "api_rss_bytes": 100, "db_wal_bytes": 10, "data_dir_total_bytes": 500},
        {"t_s": 60.0, "api_rss_bytes": 160, "db_wal_bytes": 20, "data_dir_total_bytes": 560},
        {"t_s": 120.0, "api_rss_bytes": 220, "db_wal_bytes": 30, "data_dir_total_bytes": 620},
    ]
    resources = soak.aggregate_resources(samples)
    assert resources["api_rss_bytes"] == {
        "n": 3,
        "first": 100.0,
        "last": 220.0,
        "min": 100.0,
        "max": 220.0,
    }
    slopes = soak.aggregate_slopes(samples)
    assert slopes["api_rss_bytes"] == pytest.approx(60.0)  # 60 B per 60 s -> 60/min
    assert slopes["db_wal_bytes"] == pytest.approx(10.0)
    assert slopes["inference_rss_bytes"] is None


# --------------------------------------------------------------------------- #
# Cancellation schedule
# --------------------------------------------------------------------------- #


def test_cancellation_schedule_is_every_nth_ordinal() -> None:
    assert soak.cancellation_schedule(10, 4) == [4, 8]
    assert soak.cancellation_schedule(12, 4) == [4, 8, 12]
    assert soak.cancellation_schedule(5, 1) == [1, 2, 3, 4, 5]


def test_cancellation_schedule_disabled_or_trivial() -> None:
    assert soak.cancellation_schedule(10, 0) == []
    assert soak.cancellation_schedule(0, 4) == []
    assert soak.should_cancel(0, 4) is False
    assert soak.should_cancel(-4, 4) is False
    assert soak.should_cancel(8, 4) is True
    assert soak.should_cancel(7, 4) is False


# --------------------------------------------------------------------------- #
# Stability verdict
# --------------------------------------------------------------------------- #

MB = 1024 * 1024


def _verdict(**overrides: object) -> dict:
    base: dict = {
        "api_rss_first": 100 * MB,
        "api_rss_last": 105 * MB,
        "db_wal_first": 1 * MB,
        "db_wal_last": 2 * MB,
        "db_first": 1 * MB,
        "db_last": 1 * MB + 500 * 1024,
        "wal_first": 100 * 1024,
        "wal_last": 200 * 1024,
        "completed_jobs": 100,
        "wal_after_checkpoint_bytes": 0,
        "integrity_ok": True,
        "retention_ok": True,
        "residual_processes": 0,
        "stale_leftover_files": 0,
        "within_ttl_files": 0,
        "failed_jobs": 0,
        "health_p95_ms": 5.0,
        "abort_reason": None,
    }
    base.update(overrides)
    return soak.stability_verdict(**base)


def _check(verdict: dict, name: str) -> dict:
    return next(check for check in verdict["checks"] if check["name"] == name)


def test_stability_verdict_stable_within_thresholds() -> None:
    verdict = _verdict(within_ttl_files=3, within_ttl_bytes=1234)
    assert verdict["stable"] is True
    assert _check(verdict, "api_rss_growth")["passed"] is True
    assert _check(verdict, "db_growth_per_job")["passed"] is True
    assert _check(verdict, "wal_after_checkpoint")["passed"] is True
    assert _check(verdict, "database_integrity")["passed"] is True
    assert _check(verdict, "retention_policy")["passed"] is True
    assert _check(verdict, "db_wal_growth_legacy")["required"] is False
    assert _check(verdict, "residual_processes")["passed"] is True
    assert _check(verdict, "leftover_files")["passed"] is True
    assert _check(verdict, "service_health")["passed"] is True
    assert verdict["thresholds"]["api_rss_growth_ratio"] == 0.10
    assert verdict["thresholds"]["db_wal_growth_bytes"] == 5 * MB
    assert verdict["thresholds"]["db_growth_per_job_bytes"] == 16 * 1024
    assert verdict["thresholds"]["wal_after_checkpoint_bytes"] == 4 * MB


def test_stability_verdict_fails_on_api_rss_growth_over_ten_percent() -> None:
    verdict = _verdict(api_rss_last=111 * MB)  # 11 % growth
    assert verdict["stable"] is False
    check = _check(verdict, "api_rss_growth")
    assert check["passed"] is False
    assert check["evaluated"] is True
    assert check["growth_bytes"] == pytest.approx(11 * MB)


def test_legacy_db_wal_cap_is_informational_only() -> None:
    # M4-R03: the old 5 MiB DB+WAL cap no longer decides stability; DB growth is
    # bounded per completed job instead.
    verdict = _verdict(db_wal_last=1 * MB + 6 * MB)
    assert verdict["stable"] is True
    check = _check(verdict, "db_wal_growth_legacy")
    assert check["passed"] is False
    assert check["required"] is False
    assert check["limit_bytes"] == 5 * MB


def test_stability_verdict_fails_on_database_growth_per_job() -> None:
    verdict = _verdict(db_last=1 * MB + 2 * MB, completed_jobs=10)  # 200 KiB/job
    assert verdict["stable"] is False
    check = _check(verdict, "db_growth_per_job")
    assert check["passed"] is False
    assert check["growth_per_job_bytes"] == pytest.approx(2 * MB / 10)


def test_stability_verdict_fails_when_wal_survives_checkpoint() -> None:
    verdict = _verdict(wal_after_checkpoint_bytes=5 * MB)
    assert verdict["stable"] is False
    assert _check(verdict, "wal_after_checkpoint")["passed"] is False


def test_stability_verdict_wal_churn_is_reported_not_failed() -> None:
    verdict = _verdict(wal_peak_churn_bytes=20 * MB)
    assert verdict["stable"] is True
    check = _check(verdict, "db_wal_growth_legacy")
    assert check["wal_peak_churn_bytes"] == pytest.approx(20 * MB)


def test_stability_verdict_fails_on_residual_processes_and_stale_files() -> None:
    assert _verdict(residual_processes=1)["stable"] is False
    assert _verdict(stale_leftover_files=2)["stable"] is False
    # Files still within TTL are reported but must not fail the verdict.
    assert _verdict(within_ttl_files=5)["stable"] is True


def test_stability_verdict_fails_when_aborted() -> None:
    verdict = _verdict(abort_reason="low_memory")
    assert verdict["stable"] is False
    assert _check(verdict, "service_health")["passed"] is False


def test_stability_verdict_unevaluated_growth_is_not_stable() -> None:
    verdict = _verdict(
        api_rss_first=None,
        api_rss_last=None,
        db_wal_first=None,
        db_wal_last=None,
        db_first=None,
        db_last=None,
        wal_after_checkpoint_bytes=None,
    )
    assert _check(verdict, "api_rss_growth")["evaluated"] is False
    assert _check(verdict, "db_growth_per_job")["evaluated"] is False
    assert _check(verdict, "wal_after_checkpoint")["evaluated"] is False
    assert verdict["stable"] is False


def test_stability_verdict_fails_on_failed_jobs_or_slow_health() -> None:
    assert _verdict(failed_jobs=1)["stable"] is False
    assert _check(_verdict(failed_jobs=1), "job_failures")["passed"] is False
    assert _verdict(health_p95_ms=1001.0)["stable"] is False
    assert _verdict(health_p95_ms=None)["stable"] is False


# --------------------------------------------------------------------------- #
# Data directory inspection
# --------------------------------------------------------------------------- #


def _write(path: Path, size: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


def test_inspect_data_dir_classifies_stale_and_within_ttl(tmp_path: Path) -> None:
    now = 1_000_000.0
    _write(tmp_path / "audio" / "old.bin", 10)
    _write(tmp_path / "audio" / "fresh.bin", 20)
    _write(tmp_path / "work" / "job.wav", 30)
    _write(tmp_path / "artifacts" / "out.json", 40)
    _write(tmp_path / "tmp" / "leftover.part", 50)
    _write(tmp_path / "voxmancer.db", 100)
    _write(tmp_path / "voxmancer.db-wal", 60)
    _write(tmp_path / "voxmancer.db-shm", 5)
    os.utime(tmp_path / "audio" / "old.bin", (now - 120, now - 120))
    os.utime(tmp_path / "audio" / "fresh.bin", (now - 5, now - 5))
    os.utime(tmp_path / "work" / "job.wav", (now - 120, now - 120))
    os.utime(tmp_path / "artifacts" / "out.json", (now - 120, now - 120))
    os.utime(tmp_path / "tmp" / "leftover.part", (now - 1, now - 1))

    inspection = soak.inspect_data_dir(
        tmp_path,
        retention_audio_s=60,
        retention_artifact_s=60,
        now=now,
    )

    assert inspection["database_bytes"] == 100
    assert inspection["wal_bytes"] == 60
    assert inspection["shm_bytes"] == 5

    audio = inspection["dirs"]["audio"]
    assert audio["count"] == 2
    assert audio["bytes"] == 30
    assert audio["stale_count"] == 1
    assert audio["stale_bytes"] == 10
    assert audio["within_ttl_count"] == 1
    assert audio["within_ttl_bytes"] == 20

    assert inspection["dirs"]["work"]["stale_count"] == 1
    assert inspection["dirs"]["artifacts"]["stale_count"] == 1
    # tmp is always a leak once the server has stopped.
    assert inspection["dirs"]["tmp"]["stale_count"] == 1

    assert inspection["stale_files"] == {"count": 4, "bytes": 10 + 30 + 40 + 50}
    assert inspection["within_ttl_files"] == {"count": 1, "bytes": 20}
    assert inspection["pending_sweep_files"] == {"count": 0, "bytes": 0}


def test_inspect_data_dir_grace_defers_recently_expired_files(tmp_path: Path) -> None:
    now = 1_000_000.0
    _write(tmp_path / "audio" / "expired.bin", 10)
    _write(tmp_path / "audio" / "long_dead.bin", 20)
    os.utime(tmp_path / "audio" / "expired.bin", (now - 70, now - 70))
    os.utime(tmp_path / "audio" / "long_dead.bin", (now - 200, now - 200))

    inspection = soak.inspect_data_dir(
        tmp_path,
        retention_audio_s=60,
        retention_artifact_s=60,
        sweep_grace_s=30.0,
        now=now,
    )
    audio = inspection["dirs"]["audio"]
    assert audio["pending_sweep_count"] == 1  # 70 s: past TTL, within one sweep
    assert audio["stale_count"] == 1  # 200 s: past TTL + grace
    assert inspection["pending_sweep_files"] == {"count": 1, "bytes": 10}
    assert inspection["stale_files"] == {"count": 1, "bytes": 20}


def test_inspect_data_dir_empty_is_all_zero(tmp_path: Path) -> None:
    inspection = soak.inspect_data_dir(
        tmp_path, retention_audio_s=60, retention_artifact_s=60, now=1_000_000.0
    )
    assert inspection["database_bytes"] == 0
    assert inspection["wal_bytes"] == 0
    assert inspection["stale_files"] == {"count": 0, "bytes": 0}
    assert all(value["count"] == 0 for value in inspection["dirs"].values())


# --------------------------------------------------------------------------- #
# Residual process parsing
# --------------------------------------------------------------------------- #


def test_parse_ps_output_keeps_only_marker_matches() -> None:
    text = (
        "  123 python -m voxmancer serve\n"
        "  456 /bin/crispasr -m nano.gguf -f /tmp/voxmancer-m4-soak-abc/work/x.wav\n"
        "  notapid some command\n"
        "\n"
    )
    entries = soak.parse_ps_output(text, "/tmp/voxmancer-m4-soak-abc", own_pid=123)
    assert [entry["pid"] for entry in entries] == [456]
    assert "/tmp/voxmancer-m4-soak-abc" in entries[0]["cmdline"]


def test_parse_ps_output_empty_marker_returns_nothing() -> None:
    assert soak.parse_ps_output("123 something", "") == []


# --------------------------------------------------------------------------- #
# Manifest, fingerprint and environment honesty
# --------------------------------------------------------------------------- #


def _cfg(**overrides: object) -> soak.SoakConfig:
    base: dict = {
        "audio": Path("/tmp/audio.wav"),
        "duration_s": 600.0,
        "concurrency": 2,
        "run_id": "soak-test",
        "experiment_id": "M4-E09",
    }
    base.update(overrides)
    return soak.SoakConfig(**base)


def test_build_soak_server_env_sets_concurrency_and_retention(tmp_path: Path) -> None:
    cfg = _cfg(fake=True, concurrency=2, retention_audio_s=60, retention_artifact_s=45)
    environment = soak.build_soak_server_env(cfg, tmp_path / "data")
    assert environment["VOXMANCER_HOST"] == "127.0.0.1"
    assert environment["VOXMANCER_AUTH_REQUIRED"] == "false"
    assert environment["VOXMANCER_TEST_MODE"] == "true"
    assert environment["VOXMANCER_MAX_CONCURRENT_JOBS"] == "2"
    assert int(environment["VOXMANCER_MAX_PENDING_JOBS"]) >= 2 * 2
    assert environment["VOXMANCER_RETENTION_AUDIO_S"] == "60"
    assert environment["VOXMANCER_RETENTION_ARTIFACT_S"] == "45"
    assert environment["VOXMANCER_RETENTION_SWEEP_S"] == "10"
    assert environment["VOXMANCER_ENGINE"] == "fake"


def test_manifest_labels_fake_and_documents_preliminary_run() -> None:
    cfg = _cfg(fake=True, duration_s=600.0)
    manifest = soak.build_manifest(
        cfg,
        audio_sha="a" * 64,
        audio_duration=10.0,
        server_env={"VOXMANCER_ENGINE": "fake"},
        created_at="2026-12-10T00:00:00+00:00",
        argv=["soak.py"],
    )
    assert manifest["fake"] is True
    assert manifest["scenario"] == "soak"
    assert "FAKE ENGINE" in manifest["notes"]
    assert "2 h" in manifest["protocol_note"]
    assert manifest["variables"]["concurrency"] == 2
    assert manifest["variables"]["retention_audio_s"] == 60
    assert manifest["controls"]["min_free_mib"] == 1024.0


def test_fingerprint_never_invents_gpu_availability() -> None:
    cfg = _cfg(fake=True, concurrency=3)
    fingerprint = soak.build_fingerprint(
        cfg,
        audio_sha="b" * 64,
        audio_duration=10.0,
        engine_id="fake",
        engine_version="fake",
        server_env={"VOXMANCER_ENGINE": "fake"},
        created_at="2026-12-10T00:00:00+00:00",
        argv=["soak.py"],
    )
    gpu_entries = fingerprint["gpu"]
    assert isinstance(gpu_entries, list) and gpu_entries
    assert all(isinstance(entry["available"], bool) for entry in gpu_entries)
    assert fingerprint["model"]["sha256"] is None
    assert fingerprint["engine"]["max_concurrency"] == 3
    assert fingerprint["fake"] is True


# --------------------------------------------------------------------------- #
# Sample mapping and summary
# --------------------------------------------------------------------------- #


def test_sample_from_system_maps_flat_and_data_dir_fields() -> None:
    payload = {
        "queue_depth": 1,
        "resources": {
            "cpu_utilization": 0.5,
            "process_rss_bytes": 1000,
            "inference_rss_bytes": 2000,
            "memory": {"available_bytes": 3000},
            "disk": {
                "data_dir_bytes": {
                    "audio": 10,
                    "artifacts": 20,
                    "work": 30,
                    "database": 40,
                    "wal": 5,
                    "total": 105,
                }
            },
        },
    }
    sample = soak.sample_from_system(payload)
    assert sample["api_rss_bytes"] == 1000
    assert sample["inference_rss_bytes"] == 2000
    assert sample["memory_available_bytes"] == 3000
    assert sample["queue_depth"] == 1
    assert sample["db_wal_bytes"] == 45
    assert sample["data_dir_total_bytes"] == 105
    assert sample["data_dir_bytes"]["wal"] == 5


def _synthetic_inspection() -> dict:
    return {
        "database_bytes": 4096,
        "wal_bytes": 2048,
        "shm_bytes": 32,
        "dirs": {},
        "files": [],
        "stale_files": {"count": 0, "bytes": 0},
        "pending_sweep_files": {"count": 2, "bytes": 50},
        "within_ttl_files": {"count": 1, "bytes": 100},
    }


def test_build_summary_with_synthetic_records() -> None:
    cfg = _cfg(fake=True, duration_s=600.0)
    records = [
        {
            "status": "completed",
            "http_status": 202,
            "cancel_scheduled": False,
            "error_code": None,
        },
        {
            "status": "cancelled",
            "http_status": 202,
            "cancel_scheduled": True,
            "error_code": "cancelled",
        },
        {
            "status": "failed",
            "http_status": 202,
            "cancel_scheduled": False,
            "error_code": "engine_error",
        },
        {
            "status": "failed",
            "http_status": 429,
            "cancel_scheduled": False,
            "error_code": "http_429",
        },
    ]
    samples = [
        {
            "t_s": t,
            "api_rss_bytes": 1000 + t // 4,  # +50 over 200 s -> 15/min
            "inference_rss_bytes": 5000,
            "memory_available_bytes": 4 * MB,
            "cpu_utilization": 0.5,
            "queue_depth": 0,
            "inference_in_flight": 1,
            "db_wal_bytes": 1000 + t // 2,
            "data_dir_total_bytes": 2000 + t,
            "data_dir_bytes": {"wal": 100 + t // 2, "database": 1000},
        }
        for t in (0, 60, 120, 180, 240)
    ]
    summary = soak.build_summary(
        cfg,
        records=records,
        samples=samples,
        health_ms=[5.0, 10.0, 20.0, 40.0],
        inspection=_synthetic_inspection(),
        checkpoint={
            "available": True,
            "integrity_ok": True,
            "wal_bytes_after": 0,
            "db_bytes_after": 2 * MB,
        },
        residual_processes=[],
        terminated={},
        abort_reason=None,
        engine_id="fake",
        engine_version="fake",
        audio_sha="c" * 64,
        audio_duration=10.0,
        server_env={"VOXMANCER_ENGINE": "fake"},
        duration_s_actual=300.0,
    )

    jobs = summary["jobs"]
    assert jobs["submitted"] == 3  # HTTP 202 only
    assert jobs["attempted"] == 4
    assert jobs["completed"] == 1
    assert jobs["cancelled"] == 1
    assert jobs["failed"] == 2
    assert jobs["cancel_scheduled"] == 1
    assert jobs["failure_codes"] == {"engine_error": 1, "http_429": 1}

    assert summary["health_ms"]["n"] == 4
    assert summary["health_ms"]["p50"] == pytest.approx(15.0)
    assert summary["resources"]["api_rss_bytes"]["first"] == 1000
    assert summary["resources"]["api_rss_bytes"]["last"] == 1000 + 240 // 4
    assert summary["slopes_per_minute"]["api_rss_bytes"] == pytest.approx(15.0)
    assert summary["slopes_per_minute"]["db_wal_bytes"] == pytest.approx(30.0)

    assert summary["fake"] is True
    assert summary["stable"] is False
    assert _check(summary["stability"], "job_failures")["passed"] is False
    assert any("Preliminary" in item for item in summary["limitations"])
    assert summary["retention"]["database_bytes"] == 4096
    assert summary["residual"] == {"processes": [], "terminated": {}}


# --------------------------------------------------------------------------- #
# Optional fake end-to-end smoke (opt-in; skipped by default)
# --------------------------------------------------------------------------- #


@pytest.mark.skipif(
    os.environ.get("VOXMANCER_SOAK_SMOKE") != "1",
    reason="set VOXMANCER_SOAK_SMOKE=1 to run the 10 s fake server smoke",
)
def test_fake_server_smoke(tmp_path: Path) -> None:
    audio = tmp_path / "smoke.wav"
    with wave.open(str(audio), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x00" * 16000)

    cfg = soak.SoakConfig(
        audio=audio,
        duration_s=10.0,
        concurrency=2,
        interval_s=1.0,
        cancel_every=2,
        cancel_delay_s=0.5,
        retention_audio_s=5,
        retention_artifact_s=5,
        fake=True,
        fake_delay_s=0.4,
        port=8099,
        out=tmp_path / "out",
        run_id="soak-smoke",
        sample_interval_s=0.5,
        health_interval_s=0.5,
    )
    assert soak.run_harness(cfg, argv=["soak.py"]) == 0
    summary_path = tmp_path / "out" / "soak-smoke" / "summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["fake"] is True
    assert summary["jobs"]["attempted"] >= 2


def test_inference_process_sampler_is_explicit_for_absent_marker() -> None:
    # A random marker cannot appear in any live command line; an empty reading
    # must be explicit, never fabricated.
    import secrets

    result = soak.sample_inference_processes("voxmancer-m4-" + secrets.token_hex(16))
    assert result["count"] == 0
    assert result["rss_bytes"] == 0
    assert result["pss_bytes"] is None


def test_sample_has_separate_db_wal_and_temperature_fields() -> None:
    sample = soak._empty_sample()
    assert "db_bytes" in sample
    assert "wal_bytes" in sample
    assert "inference_pss_bytes" in sample
    assert "inference_processes" in sample
    assert "temperature_celsius_max" in sample


# --------------------------------------------------------------------------- #
# M7.7 scenario environment
# --------------------------------------------------------------------------- #


def test_scenario_environment_is_opt_in(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("VOXMANCER_SOAK_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("VOXMANCER_SOAK_DIARIZATION_BACKEND", raising=False)
    cfg = soak.SoakConfig(
        audio=tmp_path / "a.wav",
        duration_s=1.0,
        out=tmp_path,
        run_id="r",
        fake=True,
    )
    environment = soak.build_soak_server_env(cfg, tmp_path / "data")
    assert "VOXMANCER_LLM_BASE_URL" not in environment
    assert "VOXMANCER_DIARIZATION_BACKEND" not in environment


def test_scenario_environment_maps_only_explicit_soak_variables(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("VOXMANCER_SOAK_LLM_BASE_URL", "http://127.0.0.1:18000/v1")
    monkeypatch.setenv("VOXMANCER_SOAK_LLM_MODEL", "stub-model")
    monkeypatch.setenv("VOXMANCER_SOAK_DIARIZATION_BACKEND", "sherpa-onnx")
    monkeypatch.setenv("VOXMANCER_SOAK_DIARIZATION_SEGMENTATION_MODEL", "/m/seg.onnx")
    monkeypatch.setenv("VOXMANCER_CRISPASR_SHA256", "a" * 64)
    cfg = soak.SoakConfig(
        audio=tmp_path / "a.wav",
        duration_s=1.0,
        out=tmp_path,
        run_id="r",
        fake=True,
    )
    environment = soak.build_soak_server_env(cfg, tmp_path / "data")
    assert environment["VOXMANCER_LLM_BASE_URL"] == "http://127.0.0.1:18000/v1"
    assert environment["VOXMANCER_LLM_MODEL"] == "stub-model"
    assert environment["VOXMANCER_DIARIZATION_BACKEND"] == "sherpa-onnx"
    assert environment["VOXMANCER_DIARIZATION_SEGMENTATION_MODEL"] == "/m/seg.onnx"
    assert environment["VOXMANCER_CRISPASR_SHA256"] == "a" * 64


def test_residual_scan_ignores_harness_observers(tmp_path: Path) -> None:
    marker = str(tmp_path)
    text = "\n".join(
        [
            f"100 python tools/bench/soak_observer.py --data-dir {marker}",
            f"101 /usr/bin/crispasr -m model -f {marker}/audio/x.wav",
            f"102 python -m voxmancer.analysis.diarization_worker --request {marker}/work/x.json",
            "103 unrelated --flag value",
        ]
    )
    entries = soak.parse_ps_output(text, marker)
    filtered = [
        entry
        for entry in entries
        if any(hint in entry["cmdline"] for hint in soak.RESIDUAL_HINTS)
    ]
    assert [entry["pid"] for entry in filtered] == [101, 102]
