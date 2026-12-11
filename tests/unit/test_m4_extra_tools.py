from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools" / "bench"))
sys.path.insert(0, str(REPO_ROOT / "tools" / "datasets"))
sys.path.insert(0, str(REPO_ROOT / "tools" / "profiles"))

import check_profiles  # noqa: E402
import host_probe  # noqa: E402
import review_natural_tech  # noqa: E402
import rss_investigate  # noqa: E402
import thread_probe  # noqa: E402


def _t(seconds: int) -> str:
    return (datetime(2026, 12, 11, tzinfo=UTC) + timedelta(seconds=seconds)).isoformat()


def test_series_stats_supports_nested_keys() -> None:
    samples = [
        {"elapsed_s": 0, "api": {"rss_bytes": 100}},
        {"elapsed_s": 60, "api": {"rss_bytes": 160}},
        {"elapsed_s": 120, "api": {"rss_bytes": 220}},
    ]
    stats = rss_investigate._series_stats(samples, "api.rss_bytes")
    assert stats["n"] == 3
    assert stats["delta"] == 120
    assert stats["slope_per_min"] == 60.0


def test_analyze_marks_reusable_plateau() -> None:
    cfg = rss_investigate.Config(audio=Path("x.wav"), cycles=2, load_s=10, rest_s=5)
    samples = []
    for cycle in (1, 2):
        for phase, offset in (("load", 0), ("rest", 30)):
            samples.append(
                {
                    "wall_utc": _t(cycle * 100 + offset),
                    "elapsed_s": cycle * 100 + offset,
                    "phase": phase,
                    "cycle": cycle,
                    "api": {
                        "rss_bytes": 1000,
                        "pss_bytes": 900,
                        "private_dirty_bytes": 800,
                    },
                    "tree": {
                        "pipeline_rss_bytes": 200,
                        "engine_rss_bytes": 150,
                        "ffmpeg_rss_bytes": 10,
                    },
                }
            )
    probe = [
        {
            "wall_utc": _t(cycle * 100 + 30),
            "tracemalloc_current_bytes": 500,
            "tracemalloc_top": [{"size_bytes": 100, "frames": [{"file": "app.py", "line": 1}]}],
        }
        for cycle in (1, 2)
    ]
    result = rss_investigate.analyze(samples, probe, cfg)
    assert len(result["cycles"]) == 2
    assert result["verdict"] == "reusable_plateau"
    assert result["summary"]["rss_growth_bytes"] == 0


def _run(threads: int, cores: float, wall: float) -> dict:
    return {
        "threads_arg": threads,
        "variant": "default",
        "wall_s": wall,
        "engine_s": wall - 1,
        "avg_cores": cores,
        "max_threads": 31,
        "hot_threads": [{"cpu_s": wall * 0.3, "name": "crispasr"} for _ in range(4)],
    }


def test_thread_summary_does_not_claim_scaling_without_core_change() -> None:
    runs = [
        _run(1, 4.1, 10.0),
        _run(2, 4.1, 10.1),
        _run(4, 3.9, 11.0),
        _run(8, 3.9, 11.1),
    ]
    summary = thread_probe.summarize(runs)
    assert summary["cores_dispersion_pct"] < 10
    assert summary["conclusion"] == "thread_flag_no_scalable_effect"
    assert summary["cause_identified"] is False


def test_review_apply_marks_human_validated_and_rejected() -> None:
    rows = [
        {"clip_id": "a", "reference": "uno", "reference_status": "pending_human_validation"},
        {"clip_id": "b", "reference": "dos", "reference_status": "pending_human_validation"},
    ]
    decisions = {
        "reviewed_at": _t(0),
        "items": [
            {"clip_id": "a", "decision": "edited", "reference": "uno corregido"},
            {"clip_id": "b", "decision": "rejected", "reference": "dos"},
        ],
    }
    updated, counts = review_natural_tech.apply_decisions(
        rows, decisions, reviewed_by="owner", allow_partial=True
    )
    assert counts == {"approved": 0, "edited": 1, "rejected": 1, "missing": 0}
    assert updated[0]["reference"] == "uno corregido"
    assert updated[0]["reference_status"] == "human_validated"
    assert updated[0]["reference_previous"] == "uno"
    assert updated[1]["reference_status"] == "rejected"


def test_candidate_profiles_are_internally_consistent() -> None:
    results = [
        check_profiles.check(path) for path in sorted(check_profiles.PROFILE_DIR.glob("*.env"))
    ]
    assert len(results) == 5
    assert all(item["ok"] for item in results), [item for item in results if not item["ok"]]


def test_host_probe_slug_is_stable() -> None:
    assert host_probe.slug("AMD Ryzen 9 9900X 12-Core Processor") == (
        "amd-ryzen-9-9900x-12-core-processor"
    )
