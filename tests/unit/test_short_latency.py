"""NFR-10: keep warmups and mismatched results out of latency claims."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "bench"))

import short_latency  # noqa: E402


@pytest.mark.parametrize("problem", [None, "missing", "different"])
def test_summary_requires_all_pairs_and_matching_finals(
    tmp_path: Path, problem: str | None
) -> None:
    plan = {
        "scenario": {"file": [1]},
        "reps": 2,
        "systems": ["A", "B"],
        "seed": 20261210,
        "bootstrap": {"resamples": 10},
    }
    short_latency.write(tmp_path / "manifest.json", plan)
    rows = [
        {
            "scenario": "file",
            "system": side,
            "status": "ok",
            "rep": rep,
            "audio_duration_s": 1,
            "output_sha256": "same",
            "e2e_s": 100 if rep < 0 else (1 if side == "A" else 0.75),
        }
        for rep in (-1, 0, 1)
        for side in ("A", "B")
    ]
    if problem == "missing":
        rows.pop()
    elif problem == "different":
        rows[-1]["output_sha256"] = "different"
    (tmp_path / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    if problem:
        with pytest.raises(ValueError):
            short_latency.summary(tmp_path)
        return
    short_latency.summary(tmp_path)
    stats = json.loads((tmp_path / "summary.json").read_text())
    assert stats["measured"] == 4
    assert stats["cases"][0]["delta_p50_s"] == -0.25
    assert stats["file_e2e_s"]["ci95"] == [-0.25, -0.25]


def test_resident_summary_separates_first_load_from_reuse(tmp_path: Path) -> None:
    plan = {
        "experiment_id": "resident-latency",
        "scenario": {"first": [1], "file": [1]},
        "reps": 1,
        "systems": ["A", "B"],
        "seed": 20261210,
        "bootstrap": {"resamples": 10},
    }
    short_latency.write(tmp_path / "manifest.json", plan)
    rows = []
    for mode in ("first", "file"):
        for side in ("A", "B"):
            warm = side == "B" and mode == "file"
            rows.append(
                {
                    "scenario": mode,
                    "system": side,
                    "status": "ok",
                    "rep": 0,
                    "audio_duration_s": 1,
                    "output_sha256": "same",
                    "e2e_s": 0.2 if warm else 0.6,
                    "process_kind": "server" if side == "B" else "cli",
                    "run_kind": "warm_page_cache_uncontrolled" if warm else "cold_uncontrolled",
                    "model_resident": warm,
                    "cold_start_s": 0.35,
                    "ready_rss_bytes": 100,
                    "worker_rss_bytes": 200,
                    "worker_hwm_bytes": 250,
                }
            )
    path = tmp_path / "results.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    short_latency.summary(tmp_path)
    stats = json.loads((tmp_path / "summary.json").read_text())
    assert stats["first_e2e_s"]["mean_delta_s"] == 0
    assert stats["file_e2e_s"]["mean_delta_s"] == pytest.approx(-0.4)
    assert stats["server"]["median_startup_s"] == 0.35
    rows[-1]["model_resident"] = False
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    with pytest.raises(ValueError, match="residency"):
        short_latency.summary(tmp_path)


def test_sample_records_scenario_for_grouping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    import httpx

    monkeypatch.setattr(short_latency, "measure", lambda *_: {"e2e_s": 0.6})
    with httpx.Client(trust_env=False) as client:
        row = short_latency.sample(client, os.getpid(), tmp_path / "input", "first", None)
    assert row["scenario"] == "first"
    assert row["status"] == "ok"
