#!/usr/bin/env python3
"""Term recall for the synthetic technical evaluation set (M4-E05).

The synthetic manifest carries a curated `terms` list per clip. This tool checks
whether those terms survive transcription, using the same normalizer as the
WER/CER scorer. It is a complement, not a replacement for human term review.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

BENCH_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BENCH_DIR))

from scoring import normalize  # noqa: E402


def contains_sequence(tokens: Sequence[str], term: Sequence[str]) -> bool:
    if not term:
        return True
    width = len(term)
    return any(
        list(tokens[index : index + width]) == list(term)
        for index in range(len(tokens) - width + 1)
    )


def clip_recall(terms: Iterable[str], text: str) -> tuple[int, int, list[str], list[str]]:
    tokens = normalize(text).split()
    present: list[str] = []
    missing: list[str] = []
    for term in terms:
        term_tokens = normalize(term).split()
        if contains_sequence(tokens, term_tokens):
            present.append(term)
        else:
            missing.append(term)
    return len(present), len(present) + len(missing), present, missing


def load_manifest(path: Path) -> dict[str, dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        rows[str(row["clip_id"])] = row
    return rows


def load_first_ok(path: Path, system: str | None = None) -> dict[str, dict[str, Any]]:
    first: dict[str, dict[str, Any]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("status") != "ok":
            continue
        if system is not None and row.get("system") != system:
            continue
        first.setdefault(str(row["clip_id"]), row)
    return first


def analyze(
    manifest: dict[str, dict[str, Any]],
    results: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    clips: list[dict[str, Any]] = []
    by_category: dict[str, dict[str, int]] = {}
    total_present = 0
    total_terms = 0
    for clip_id in sorted(results):
        clip = manifest.get(clip_id)
        if clip is None:
            continue
        terms = [str(term) for term in clip.get("terms") or []]
        text = str(results[clip_id].get("text") or "")
        present, count, present_terms, missing = clip_recall(terms, text)
        total_present += present
        total_terms += count
        category = str(clip.get("category") or "unknown")
        bucket = by_category.setdefault(category, {"present": 0, "terms": 0})
        bucket["present"] += present
        bucket["terms"] += count
        clips.append(
            {
                "clip_id": clip_id,
                "category": category,
                "present": present,
                "terms": count,
                "recall": present / count if count else None,
                "present_terms": present_terms,
                "missing_terms": missing,
            }
        )
    for bucket in by_category.values():
        bucket["recall"] = bucket["present"] / bucket["terms"] if bucket["terms"] else None
    return {
        "clips": len(clips),
        "terms": total_terms,
        "present": total_present,
        "term_recall": total_present / total_terms if total_terms else None,
        "by_category": dict(sorted(by_category.items())),
        "per_clip": clips,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Term recall for a benchmark results file")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--system", default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    summary = analyze(
        load_manifest(args.manifest),
        load_first_ok(args.results, args.system),
    )
    payload = json.dumps(summary, ensure_ascii=False, indent=2) + "\n"
    if args.out is None:
        print(payload, end="")
    else:
        args.out.write_text(payload, encoding="utf-8")
        print(f"{summary['clips']} clips, term_recall={summary['term_recall']:.4f} -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
