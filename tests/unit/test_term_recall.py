from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "bench"))

from term_recall import analyze, clip_recall, contains_sequence  # noqa: E402


def test_contains_sequence_respects_token_boundaries() -> None:
    tokens = "hola api mundo".split()
    assert contains_sequence(tokens, "api".split())
    assert contains_sequence(tokens, "hola api".split())
    assert not contains_sequence(tokens, "ap".split())


def test_clip_recall_keeps_diacritics_and_commands() -> None:
    present, count, present_terms, missing = clip_recall(
        ["API", "docker compose up", "configuración"],
        "La api arranca con docker compose up en la configuración nueva.",
    )
    assert (present, count) == (3, 3)
    assert present_terms == ["API", "docker compose up", "configuración"]
    assert missing == []


def test_clip_recall_reports_missing_terms() -> None:
    present, count, _, missing = clip_recall(["gpu", "10.0.0.12"], "la gpu está lista")
    assert (present, count) == (1, 2)
    assert missing == ["10.0.0.12"]


def test_analyze_aggregates_by_category_and_first_success() -> None:
    manifest = {
        "a": {"category": "acronyms", "terms": ["api", "sql"]},
        "b": {"category": "linux-commands", "terms": ["grep", "tail"]},
    }
    results = {
        "a": {"status": "ok", "text": "la api usa sql"},
        "b": {"status": "ok", "text": "usa grep"},
    }
    summary = analyze(manifest, results)
    assert summary["clips"] == 2
    assert summary["terms"] == 4
    assert summary["present"] == 3
    assert summary["term_recall"] == 0.75
    assert summary["by_category"]["acronyms"]["recall"] == 1.0
    assert summary["by_category"]["linux-commands"]["recall"] == 0.5


def test_loaders_and_cli(tmp_path: Path, capsys: object) -> None:
    from term_recall import main

    manifest_path = tmp_path / "manifest.jsonl"
    results_path = tmp_path / "results.jsonl"
    manifest_path.write_text(
        json.dumps({"clip_id": "a", "category": "x", "terms": ["api"]}) + "\n",
        encoding="utf-8",
    )
    results_path.write_text(
        json.dumps({"clip_id": "a", "status": "ok", "text": "api"}) + "\n",
        encoding="utf-8",
    )
    out = tmp_path / "summary.json"
    code = main(
        ["--manifest", str(manifest_path), "--results", str(results_path), "--out", str(out)]
    )
    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["term_recall"] == 1.0
