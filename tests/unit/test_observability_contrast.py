"""Unit tests for the M4-E01 observability contrast harness.

Only pure helpers are exercised here: /proc parsing, process-tree aggregation,
deviation and tolerance maths, sample pairing and summary building. No server,
no engine, no network and no subprocess is started. A ``--fake`` smoke run is
done manually, not in the unit suite.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

BENCH_DIR = Path(__file__).resolve().parents[2] / "tools" / "bench"
sys.path.insert(0, str(BENCH_DIR))

import observability_contrast as oc  # noqa: E402

KB = 1024


# --------------------------------------------------------------------------- #
# /proc fixtures
# --------------------------------------------------------------------------- #


def _stat_line(
    *,
    pid: int,
    comm: str,
    ppid: int,
    utime: int,
    stime: int,
    rss_pages: int,
) -> str:
    """Build a /proc/<pid>/stat line with the fields the harness reads."""
    after = ["S"] + ["0"] * 21  # rest[0] is field 3 (state)
    after[1] = str(ppid)
    after[11] = str(utime)
    after[12] = str(stime)
    after[21] = str(rss_pages)
    return f"{pid} ({comm}) " + " ".join(after)


def _write_proc_tree(root: Path) -> Path:
    """Create a small fake /proc tree: 100 -> {200 -> 300, 201}; 999 unrelated."""
    proc = root / "proc"
    spec = {
        100: {"ppid": 0, "rss_kb": 1000, "pss_kb": 800},
        200: {"ppid": 100, "rss_kb": 2000, "pss_kb": 1500},
        201: {"ppid": 100, "rss_kb": 500, "pss_kb": None},
        300: {"ppid": 200, "rss_kb": 300, "pss_kb": 250},
        999: {"ppid": 1, "rss_kb": 9999, "pss_kb": 9999},
    }
    for pid, info in spec.items():
        directory = proc / str(pid)
        directory.mkdir(parents=True)
        (directory / "stat").write_text(
            _stat_line(
                pid=pid,
                comm=f"proc {pid}",
                ppid=info["ppid"],
                utime=10,
                stime=5,
                rss_pages=info["rss_kb"] // 4,
            ),
            encoding="utf-8",
        )
        (directory / "status").write_text(
            f"Name:\tproc {pid}\nVmRSS:\t{info['rss_kb']} kB\nVmHWM:\t{info['rss_kb']} kB\n",
            encoding="utf-8",
        )
        if info["pss_kb"] is not None:
            (directory / "smaps_rollup").write_text(
                f"Rss:\t{info['rss_kb']} kB\nPss:\t{info['pss_kb']} kB\n",
                encoding="utf-8",
            )
    return proc


# --------------------------------------------------------------------------- #
# /proc parsing
# --------------------------------------------------------------------------- #


def test_parse_proc_status_and_status_memory() -> None:
    text = "Name:\tpython\nVmPeak:\t 9000 kB\nVmRSS:\t 2048 kB\nVmHWM:\t 4096 kB\nThreads:\t4\n"
    values = oc.parse_proc_status(text)
    assert values["VmRSS"] == 2048 * KB
    assert values["VmHWM"] == 4096 * KB
    assert oc.status_memory(text) == (2048 * KB, 4096 * KB)


def test_status_memory_missing_fields_are_none_not_zero() -> None:
    assert oc.status_memory("Name:\tpython\nThreads:\t4\n") == (None, None)


def test_parse_proc_stat_handles_parentheses_in_comm() -> None:
    line = _stat_line(pid=42, comm="weird (name) here", ppid=7, utime=100, stime=50, rss_pages=10)
    parsed = oc.parse_proc_stat(line)
    assert parsed is not None
    assert parsed.pid == 42
    assert parsed.comm == "weird (name) here"
    assert parsed.ppid == 7
    assert parsed.utime == 100
    assert parsed.stime == 50
    assert parsed.jiffies == 150
    assert parsed.rss_pages == 10


@pytest.mark.parametrize("text", ["", "not a stat line", "42 (python) S 1 2 3"])
def test_parse_proc_stat_rejects_malformed(text: str) -> None:
    assert oc.parse_proc_stat(text) is None


def test_parse_smaps_rollup() -> None:
    values = oc.parse_smaps_rollup("Rss:\t 120 kB\nPss:\t  60 kB\nPss_Anon:\t 40 kB\n")
    assert values["Rss"] == 120 * KB
    assert values["Pss"] == 60 * KB


def test_parse_meminfo() -> None:
    values = oc.parse_meminfo(
        "MemTotal:\t11774000 kB\nMemAvailable:\t3000000 kB\nHugePages_Total:\t0\n"
    )
    assert values["MemTotal"] == 11774000 * KB
    assert values["MemAvailable"] == 3000000 * KB
    assert values["HugePages_Total"] == 0


def test_parse_host_cpu_stat_matches_idle_plus_iowait() -> None:
    text = "cpu  10 5 20 100 10 2 3 1 0 0\ncpu0 1 2 3 4 5 6 7 8 0 0\n"
    parsed = oc.parse_host_cpu_stat(text)
    assert parsed == (151.0, 110.0)


def test_parse_host_cpu_stat_missing_or_malformed() -> None:
    assert oc.parse_host_cpu_stat("") is None
    assert oc.parse_host_cpu_stat("intr 123\n") is None
    assert oc.parse_host_cpu_stat("cpu 1 2 x 4\n") is None


# --------------------------------------------------------------------------- #
# CPU maths
# --------------------------------------------------------------------------- #


def test_cpu_utilization_from_two_stat_samples() -> None:
    assert oc.cpu_utilization((100.0, 50.0), (200.0, 60.0)) == pytest.approx(0.9)
    assert oc.cpu_utilization((100.0, 50.0), (100.0, 50.0)) is None
    assert oc.cpu_utilization(None, (200.0, 60.0)) is None


def test_process_cpu_cores_uses_wall_window_and_clk_tck() -> None:
    assert oc.process_cpu_cores(100, 1.0, 100) == pytest.approx(1.0)
    assert oc.process_cpu_cores(100, 2.0, 100) == pytest.approx(0.5)
    assert oc.process_cpu_cores(10, 0.0, 100) is None
    assert oc.process_cpu_cores(None, 1.0, 100) is None
    assert oc.process_cpu_cores(10, 1.0, 0) is None


# --------------------------------------------------------------------------- #
# Process tree
# --------------------------------------------------------------------------- #


def test_read_proc_table_and_descendants(tmp_path: Path) -> None:
    proc = _write_proc_tree(tmp_path)
    table = oc.read_proc_table(proc)
    assert set(table) == {100, 200, 201, 300, 999}
    assert oc.descendants(proc, 100) == [200, 201, 300]
    assert oc.descendants(proc, 200) == [300]
    assert oc.descendants(proc, 999) == []
    assert oc.descendants(proc, None) == []


def test_aggregate_tree_memory(tmp_path: Path) -> None:
    proc = _write_proc_tree(tmp_path)
    tree = oc.aggregate_tree_memory(proc, 100)
    assert tree.root_rss_bytes == 1000 * KB
    assert tree.descendant_rss_bytes == (2000 + 500 + 300) * KB
    assert tree.rss_bytes == (1000 + 2000 + 500 + 300) * KB
    # 201 has no smaps_rollup, so its Pss is simply absent, not zero-invented.
    assert tree.pss_bytes == (800 + 1500 + 250) * KB
    assert tree.processes == 4
    assert tree.pids == (100, 200, 201, 300)


def test_aggregate_tree_memory_without_root_pid_is_empty() -> None:
    tree = oc.aggregate_tree_memory(Path("/nonexistent"), None)
    assert tree.rss_bytes is None
    assert tree.pss_bytes is None
    assert tree.descendant_rss_bytes is None
    assert tree.processes == 0


def test_aggregate_tree_memory_root_only_has_no_descendant_rss(tmp_path: Path) -> None:
    proc = tmp_path / "proc"
    (proc / "7").mkdir(parents=True)
    (proc / "7" / "status").write_text("VmRSS:\t512 kB\n", encoding="utf-8")
    (proc / "7" / "stat").write_text(
        _stat_line(pid=7, comm="solo", ppid=1, utime=0, stime=0, rss_pages=128),
        encoding="utf-8",
    )
    tree = oc.aggregate_tree_memory(proc, 7)
    assert tree.root_rss_bytes == 512 * KB
    assert tree.descendant_rss_bytes is None
    assert tree.rss_bytes == 512 * KB


def test_dir_total_bytes(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "one.bin").write_bytes(b"x" * 10)
    (tmp_path / "two.bin").write_bytes(b"y" * 5)
    assert oc.dir_total_bytes(tmp_path) == 15
    assert oc.dir_total_bytes(None) is None


# --------------------------------------------------------------------------- #
# Deviation and tolerance
# --------------------------------------------------------------------------- #


def test_deviation_uses_independent_as_reference() -> None:
    assert oc.deviation(110.0, 100.0) == {
        "absolute": pytest.approx(10.0),
        "relative": pytest.approx(0.1),
    }
    assert oc.deviation(100.0, 100.0) == {"absolute": 0.0, "relative": 0.0}
    assert oc.deviation(5.0, 0.0) == {"absolute": 5.0, "relative": None}
    assert oc.deviation(None, 100.0) == {"absolute": None, "relative": None}
    assert oc.deviation(100.0, None) == {"absolute": None, "relative": None}


def test_tolerance_limit_prefers_absolute_floor_for_small_values() -> None:
    assert oc.tolerance_limit(0.0, 0.05, 2.0) == 2.0
    assert oc.tolerance_limit(100.0, 0.05, 2.0) == 5.0
    assert oc.tolerance_limit(None, 0.05, 2.0) == 2.0


def test_within_tolerance() -> None:
    assert oc.within_tolerance(4.0, 100.0, 0.05, 1.0) is True
    assert oc.within_tolerance(5.0, 100.0, 0.05, 1.0) is True  # boundary is inclusive
    assert oc.within_tolerance(5.01, 100.0, 0.05, 1.0) is False
    assert oc.within_tolerance(0.5, 0.0, 0.05, 1.0) is True  # absolute floor
    assert oc.within_tolerance(None, 100.0, 0.05, 1.0) is False


def test_percentile_and_summary_stats() -> None:
    assert oc.percentile([], 0.5) is None
    assert oc.percentile([7.0], 0.99) == 7.0
    assert oc.percentile([1.0, 2.0, 3.0], 0.5) == 2.0
    assert oc.percentile([0.0, 10.0], 0.95) == pytest.approx(9.5)

    stats = oc.summary_stats([1.0, 2.0, 3.0, 4.0])
    assert stats["n"] == 4
    assert stats["mean"] == pytest.approx(2.5)
    assert stats["median"] == pytest.approx(2.5)
    assert stats["max"] == 4.0
    assert oc.summary_stats([]) == {
        "n": 0,
        "mean": None,
        "median": None,
        "p95": None,
        "max": None,
    }


def test_spread_is_the_uncertainty_envelope() -> None:
    assert oc.spread([100.0, 120.0, 110.0]) == 20.0
    assert oc.spread([100.0, None, 90.0]) == 10.0
    assert oc.spread([100.0]) is None
    assert oc.spread([None, None]) is None


# --------------------------------------------------------------------------- #
# Value extraction
# --------------------------------------------------------------------------- #


def test_get_path_and_as_number() -> None:
    payload = {"a": {"b": {"c": 5}}, "nan": float("nan"), "flag": True, "zero": 0}
    assert oc.get_path(payload, "a.b.c") == 5
    assert oc.get_path(payload, "a.b.missing") is None
    assert oc.get_path(payload, "a") == {"b": {"c": 5}}
    assert oc.get_path(payload, "missing.x") is None

    assert oc.as_number(5) == 5.0
    assert oc.as_number(5.5) == 5.5
    assert oc.as_number(0) == 0.0
    assert oc.as_number(float("nan")) is None
    assert oc.as_number(float("inf")) is None
    assert oc.as_number(True) is None
    assert oc.as_number("5") is None
    assert oc.as_number(None) is None


# --------------------------------------------------------------------------- #
# Metric analysis
# --------------------------------------------------------------------------- #


def _definition(**overrides: object) -> oc.MetricDefinition:
    base = {
        "key": "test.metric",
        "vox_path": "vox",
        "indep_path": "indep",
        "unit": "bytes",
        "description": "test",
        "limitation": "none",
        "rel_tol": 0.05,
        "abs_tol": 1.0,
    }
    base.update(overrides)
    return oc.MetricDefinition(**base)  # type: ignore[arg-type]


def test_analyze_metric_measured_and_passing() -> None:
    pairs = [(100.0, 100.0, None), (101.0, 100.0, None), (104.0, 100.0, None)]
    entry = oc.analyze_metric(_definition(), pairs, pass_fraction=0.95)
    assert entry["status"] == "measured"
    assert entry["n"] == 3
    assert entry["verdict"]["within_tolerance_count"] == 3
    assert entry["verdict"]["pass"] is True
    assert entry["verdict"]["strict_pass"] is True
    assert entry["abs_deviation"]["max"] == pytest.approx(4.0)


def test_analyze_metric_fails_when_too_many_pairs_are_outside() -> None:
    pairs = [(100.0, 100.0, None), (90.0, 100.0, None), (90.0, 100.0, None)]
    entry = oc.analyze_metric(_definition(), pairs, pass_fraction=0.95)
    assert entry["verdict"]["within_tolerance_count"] == 1
    assert entry["verdict"]["pass"] is False
    assert entry["verdict"]["strict_pass"] is False


def test_analyze_metric_accepts_deviation_explained_by_host_churn() -> None:
    # 10 % off is outside the 5 % tolerance, but the host itself moved 20 % across
    # the pairing window, so the deviation is not attributable to Voxmancer.
    pairs = [(90.0, 100.0, 20.0)]
    entry = oc.analyze_metric(_definition(), pairs, pass_fraction=0.95)
    assert entry["verdict"]["pass"] is True
    assert entry["verdict"]["within_host_uncertainty_count"] == 1
    # Without the envelope the same pair fails.
    entry = oc.analyze_metric(_definition(), [(90.0, 100.0, None)], pass_fraction=0.95)
    assert entry["verdict"]["pass"] is False


def test_analyze_metric_reports_unavailable_with_reason() -> None:
    entry = oc.analyze_metric(
        _definition(unavailable_hint="no_active_inference_process"),
        [(None, None, None), (None, None, None)],
        pass_fraction=0.95,
    )
    assert entry["status"] == "unavailable"
    assert entry["n"] == 0
    assert "no_active_inference_process" in entry["unavailable_reason"]
    assert entry["verdict"] is None


def test_analyze_metric_counts_missing_sides() -> None:
    entry = oc.analyze_metric(
        _definition(),
        [(None, 100.0, None), (100.0, None, None), (100.0, 100.0, None)],
        pass_fraction=0.95,
    )
    assert entry["n"] == 1
    assert entry["missing_voxmancer"] == 1
    assert entry["missing_independent"] == 1


def test_analyze_metric_excluded_has_explicit_reason() -> None:
    entry = oc.analyze_metric(
        _definition(kind="excluded", note="shared_sampler_degenerate_window"),
        [(0.1, 0.5, None)],
        pass_fraction=0.95,
    )
    assert entry["status"] == "excluded"
    assert entry["excluded_reason"] == "shared_sampler_degenerate_window"
    assert entry["n"] == 0


def test_collect_pairs_skips_explicitly_unaligned_samples() -> None:
    samples = [
        {"aligned": True, "vox": 100.0, "indep": 100.0},
        {"aligned": False, "vox": 100.0, "indep": 100.0},
        {"aligned": None, "vox": 100.0, "indep": 100.0},
    ]
    pairs, unaligned = oc.collect_pairs(samples, _definition())
    assert unaligned == 1
    assert pairs == [(100.0, 100.0, None), (100.0, 100.0, None)]


def test_collect_pairs_reads_the_uncertainty_envelope() -> None:
    definition = _definition(uncertainty_path="uncertainty")
    samples = [{"aligned": True, "vox": 90.0, "indep": 100.0, "uncertainty": 20.0}]
    pairs, _ = oc.collect_pairs(samples, definition)
    assert pairs == [(90.0, 100.0, 20.0)]


def test_analyze_samples_and_overall_verdict() -> None:
    passing = _definition(key="passing", rel_tol=0.5, abs_tol=1.0)
    failing = _definition(key="failing", rel_tol=0.01, abs_tol=0.01)
    samples = [{"aligned": True, "vox": 100.0, "indep": 100.0}]
    metrics = oc.analyze_samples(samples, definitions=[passing], pass_fraction=0.95)
    assert oc.overall_verdict(metrics)["verdict"] == "pass"

    # Same sample fails the tight tolerance.
    metrics = oc.analyze_samples(
        [{"aligned": True, "vox": 200.0, "indep": 100.0}],
        definitions=[failing],
        pass_fraction=0.95,
    )
    assert oc.overall_verdict(metrics)["verdict"] == "fail"


def test_overall_verdict_marks_unavailable_separately() -> None:
    unavailable = _definition(key="unavailable")
    samples = [{"aligned": True, "vox": None, "indep": None}]
    metrics = oc.analyze_samples(samples, definitions=[unavailable], pass_fraction=0.95)
    overall = oc.overall_verdict(metrics)
    assert overall["verdict"] == "pass_with_unavailable"
    assert overall["unavailable"] == ["unavailable"]
    assert overall["pass"] is False


# --------------------------------------------------------------------------- #
# Duration check
# --------------------------------------------------------------------------- #


def _cfg() -> oc.RunConfig:
    return oc.RunConfig()


def test_analyze_duration_matches_probed_seconds() -> None:
    entry = oc.analyze_duration(
        before_audio_seconds=0.0,
        after_audio_seconds=12.0,
        completed_jobs=3,
        probed_duration_s=4.0,
        cfg=_cfg(),
    )
    assert entry["status"] == "measured"
    assert entry["verdict"]["pass"] is True


def test_analyze_duration_flags_a_mismatch() -> None:
    entry = oc.analyze_duration(
        before_audio_seconds=0.0,
        after_audio_seconds=100.0,
        completed_jobs=3,
        probed_duration_s=4.0,
        cfg=_cfg(),
    )
    assert entry["status"] == "measured"
    assert entry["verdict"]["pass"] is False


def test_analyze_duration_unavailable_without_jobs() -> None:
    entry = oc.analyze_duration(
        before_audio_seconds=0.0,
        after_audio_seconds=0.0,
        completed_jobs=0,
        probed_duration_s=4.0,
        cfg=_cfg(),
    )
    assert entry["status"] == "unavailable"
    assert entry["unavailable_reason"] == "no_audio_or_no_completed_job"


# --------------------------------------------------------------------------- #
# Definitions and CLI wiring
# --------------------------------------------------------------------------- #


def test_metric_definitions_are_unique_and_cover_the_contract() -> None:
    definitions = oc.metric_definitions(_cfg())
    keys = [definition.key for definition in definitions]
    assert len(keys) == len(set(keys))
    assert "system.cpu_utilization" in keys
    assert "system.process_rss_bytes" in keys
    assert "system.inference_rss_bytes" in keys
    assert "system.memory_available_bytes" in keys
    excluded = {d.key for d in definitions if d.kind == "excluded"}
    assert "metrics.cpu_utilization" in excluded
    inference = next(d for d in definitions if d.key == "system.inference_rss_bytes")
    assert inference.unavailable_hint == "no_active_inference_process"


def test_make_job_record_defaults_are_explicit() -> None:
    record = oc.make_job_record(index=1, fake=True)
    assert record["status"] == "failed"
    assert record["client_wall_s"] is None
    assert record["fake"] is True


def test_config_from_args_fake_defaults() -> None:
    args = oc._parse_args(["--fake", "--duration-s", "5", "--jobs", "0"])
    cfg = oc._config_from_args(args)
    assert cfg.fake is True
    assert cfg.attach is False
    assert cfg.duration_s == 5.0
    assert cfg.should_spin is True  # fake with no jobs exercises the CPU contrast


def test_validate_requires_audio_when_jobs_are_requested() -> None:
    args = oc._parse_args(["--fake", "--jobs", "2"])
    cfg = oc._config_from_args(args)
    with pytest.raises(oc.SetupError) as excinfo:
        oc._validate(cfg)
    assert excinfo.value.code == "audio_missing"


def test_validate_rejects_multipart_run_id() -> None:
    cfg = oc.RunConfig(run_id="bad/id")
    with pytest.raises(oc.SetupError) as excinfo:
        oc._validate(cfg)
    assert excinfo.value.code == "invalid_run_id"


def test_metrics_payload_filters_nan_and_reads_labelled_gauges() -> None:
    text = (
        "# HELP x\n"
        "voxmancer_system_cpu_utilization_ratio NaN\n"
        "voxmancer_process_resident_memory_bytes 1.048576e+08\n"
        'voxmancer_disk_utilization_ratio{path="data"} 0.61\n'
        'voxmancer_data_dir_bytes{kind="total"} 1234.0\n'
        'voxmancer_metric_available{metric="cpu"} 0\n'
    )
    payload = oc._metrics_payload(text, 1.0)
    assert payload["cpu_utilization"] is None  # NaN is unavailable, never 0
    assert payload["process_rss_bytes"] == pytest.approx(1.048576e08)
    assert payload["disk_utilization"] == 0.61
    assert payload["data_dir_bytes_total"] == 1234.0
    assert payload["availability"] == {"cpu": 0}
    assert not math.isnan(payload["process_rss_bytes"])


def test_system_payload_carries_split_rss_fields() -> None:
    payload = oc._system_payload(
        {
            "resources": {
                "process_rss_bytes": 1,
                "inference_rss_bytes": 2,
                "pipeline_rss_bytes": 3,
                "ffmpeg_rss_bytes": 4,
                "memory": {"total_bytes": 5, "available_bytes": 6},
                "disk": {"utilization": 0.5},
            }
        },
        1.0,
    )
    assert payload["inference_rss_bytes"] == 2
    assert payload["pipeline_rss_bytes"] == 3
    assert payload["ffmpeg_rss_bytes"] == 4


def test_window_is_stable_rejects_engine_transition() -> None:
    sample = {
        "independent": {"tree": {"engine_rss_bytes": 100}},
        "independent_after_system": {"tree": {"engine_rss_bytes": 200}},
    }
    assert not oc._window_is_stable(sample, "system.inference_rss_bytes")


def test_window_is_stable_accepts_small_change() -> None:
    sample = {
        "independent": {"tree": {"engine_rss_bytes": 100}},
        "independent_after_system": {"tree": {"engine_rss_bytes": 103}},
    }
    assert oc._window_is_stable(sample, "system.inference_rss_bytes")
