#!/usr/bin/env python3
"""Frame-based diarization error rate against a human reference (M6.6).

Inputs are JSON documents with ``turns`` (``start``, ``end``, ``speaker``). Labels
are cluster names, possibly different between reference and prediction; the tool
maps predicted clusters to reference speakers by maximum overlap before counting
confusion. It reports missed speech, false alarm, confusion and the raw matrix.

This is a measurement tool, not a result: numbers are only meaningful with a
consented, human-labelled reference set (D-09).

Usage:
    python tools/bench/m6_diarization_eval.py predicted.json reference.json \
        --step-ms 10 --out report.json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


def load_turns(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    turns = payload.get("turns", payload if isinstance(payload, list) else [])
    result = []
    for turn in turns:
        start = float(turn["start"])
        end = float(turn["end"])
        if end <= start:
            continue
        result.append({"start": start, "end": end, "speaker": str(turn["speaker"])})
    return result


def speaker_at(turns: list[dict[str, Any]], time_s: float) -> str | None:
    for turn in turns:
        if turn["start"] <= time_s < turn["end"]:
            return str(turn["speaker"])
    return None


def map_speakers(
    predicted: list[dict[str, Any]], reference: list[dict[str, Any]], step_s: float
) -> dict[str, str]:
    end = max([turn["end"] for turn in predicted] + [turn["end"] for turn in reference] + [0.0])
    overlap: dict[str, Counter[str]] = defaultdict(Counter)
    steps = int(end / step_s) + 1
    for index in range(steps):
        time_s = index * step_s
        ref = speaker_at(reference, time_s)
        pred = speaker_at(predicted, time_s)
        if ref is not None and pred is not None:
            overlap[pred][ref] += 1
    mapping: dict[str, str] = {}
    used: set[str] = set()
    for pred_speaker, counter in sorted(overlap.items(), key=lambda item: -sum(item[1].values())):
        for ref_speaker, _ in counter.most_common():
            if ref_speaker not in used:
                mapping[pred_speaker] = ref_speaker
                used.add(ref_speaker)
                break
    return mapping


def evaluate(
    predicted: list[dict[str, Any]],
    reference: list[dict[str, Any]],
    *,
    step_ms: int = 10,
    collar_s: float = 0.25,
) -> dict[str, Any]:
    step_s = max(1, step_ms) / 1000
    end = max([turn["end"] for turn in predicted] + [turn["end"] for turn in reference] + [0.0])
    mapping = map_speakers(predicted, reference, step_s)
    missed = 0
    false_alarm = 0
    confusion = 0
    total_ref = 0
    both = 0
    matrix: Counter[tuple[str, str]] = Counter()
    steps = int(end / step_s) + 1
    for index in range(steps):
        time_s = index * step_s
        ref = speaker_at(reference, time_s)
        pred = speaker_at(predicted, time_s)
        if collar_s > 0 and _near_boundary(time_s, reference, collar_s):
            continue
        if ref is not None:
            total_ref += 1
        if ref is not None and pred is None:
            missed += 1
        elif ref is None and pred is not None:
            false_alarm += 1
        elif ref is not None and pred is not None:
            both += 1
            matrix[(ref, str(mapping.get(pred, pred)))] += 1
            if mapping.get(pred, pred) != ref:
                confusion += 1
    denominator = max(1, total_ref)
    report = {
        "step_ms": step_ms,
        "collar_s": collar_s,
        "total_reference_s": round(total_ref * step_s, 3),
        "predicted_s": round(sum(turn["end"] - turn["start"] for turn in predicted), 3),
        "mapping": mapping,
        "missed_s": round(missed * step_s, 3),
        "false_alarm_s": round(false_alarm * step_s, 3),
        "confusion_s": round(confusion * step_s, 3),
        "der": round((missed + false_alarm + confusion) / denominator, 6),
        "reference_speakers": len({turn["speaker"] for turn in reference}),
        "predicted_speakers": len({turn["speaker"] for turn in predicted}),
        "raw_confusion": {f"{ref}->{pred}": count for (ref, pred), count in sorted(matrix.items())},
        "compared_frames": both,
    }
    return report


def _near_boundary(time_s: float, turns: list[dict[str, Any]], collar_s: float) -> bool:
    for turn in turns:
        if abs(time_s - turn["start"]) <= collar_s or abs(time_s - turn["end"]) <= collar_s:
            return True
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("predicted", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("--step-ms", type=int, default=10)
    parser.add_argument("--collar-s", type=float, default=0.25)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    report = evaluate(
        load_turns(args.predicted),
        load_turns(args.reference),
        step_ms=args.step_ms,
        collar_s=args.collar_s,
    )
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        args.out.write_text(payload, encoding="utf-8")
    else:
        sys.stdout.write(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
