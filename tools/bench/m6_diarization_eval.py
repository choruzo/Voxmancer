#!/usr/bin/env python3
"""Frame-based diarization error rate against a human reference (M6.6/M6.7).

Inputs are JSON documents with ``turns`` (``start``, ``end``, ``speaker``).
Labels are cluster names, possibly different between reference and prediction.
The optimal one-to-one mapping is computed with the Hungarian algorithm over
frame co-occurrence counts, not with a greedy first-fit.

Explicit protocol (all values are recorded in the report):

- frames of ``step_ms`` over the evaluation region ``[0, max(end))``;
- a ``collar_s`` around every reference turn boundary is excluded from the
  denominator, so an ambiguous edge is not counted as an error;
- frames with more than one reference speaker are reported as ``overlap_ref_s``
  and excluded from DER, because this tool does not claim overlapped-speech
  scoring;
- miss = reference speech with no predicted speaker;
- false alarm = predicted speech where the reference has none;
- confusion = a single reference speaker matched to a different mapped cluster,
  or more than one predicted cluster in a single-speaker reference frame;
- DER = (missed + false_alarm + confusion) / total reference speech;
- JER is reported when at least one reference speaker exists, using the same
  mapping and frame grid. It is an approximation, not a replacement for a
  reference implementation.

This is a measurement tool, not a result: numbers are only meaningful with a
consented, human-labelled reference set (D-09).

Usage:
    python tools/bench/m6_diarization_eval.py predicted.json reference.json \
        --step-ms 10 --collar-s 0.25 --out report.json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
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


def _labels(turns: list[dict[str, Any]]) -> list[str]:
    return sorted({str(turn["speaker"]) for turn in turns})


def _presence(
    turns: list[dict[str, Any]], labels: list[str], frames: int, step_s: float
) -> dict[str, bytearray]:
    arrays = {label: bytearray(frames) for label in labels}
    for turn in turns:
        array = arrays[str(turn["speaker"])]
        first = max(0, int(round(turn["start"] / step_s)))
        last = min(frames, int(round(turn["end"] / step_s)))
        for index in range(first, last):
            array[index] = 1
    return arrays


def _overlap_counts(
    predicted: dict[str, bytearray], reference: dict[str, bytearray]
) -> dict[str, Counter[str]]:
    counts: dict[str, Counter[str]] = {}
    for pred_label, pred_array in predicted.items():
        counter: Counter[str] = Counter()
        for ref_label, ref_array in reference.items():
            counter[ref_label] = sum(
                1 for left, right in zip(pred_array, ref_array, strict=True) if left and right
            )
        counts[pred_label] = counter
    return counts


def _hungarian(cost: list[list[int]]) -> list[int]:
    """Minimum-cost assignment for a square matrix (Kuhn-Munkres, O(n^3)).

    Returns ``p`` where ``p[column] = row + 1`` (0 means unassigned), matching
    the classic 1-indexed implementation.
    """
    n = len(cost)
    if n == 0:
        return []
    u = [0] * (n + 1)
    v = [0] * (n + 1)
    p = [0] * (n + 1)
    way = [0] * (n + 1)
    for row in range(1, n + 1):
        p[0] = row
        column0 = 0
        minv = [10**18] * (n + 1)
        used = [False] * (n + 1)
        while True:
            used[column0] = True
            row0 = p[column0]
            delta = 10**18
            column1 = 0
            for column in range(1, n + 1):
                if used[column]:
                    continue
                current = cost[row0 - 1][column - 1] - u[row0] - v[column]
                if current < minv[column]:
                    minv[column] = current
                    way[column] = column0
                if minv[column] < delta:
                    delta = minv[column]
                    column1 = column
            for column in range(n + 1):
                if used[column]:
                    u[p[column]] += delta
                    v[column] -= delta
                else:
                    minv[column] -= delta
            column0 = column1
            if p[column0] == 0:
                break
        while True:
            column1 = way[column0]
            p[column0] = p[column1]
            column0 = column1
            if column0 == 0:
                break
    return p


def map_speakers(
    predicted: list[dict[str, Any]],
    reference: list[dict[str, Any]],
    step_s: float,
    frames: int,
) -> tuple[dict[str, str], dict[str, Counter[str]]]:
    pred_labels = _labels(predicted)
    ref_labels = _labels(reference)
    if not pred_labels or not ref_labels:
        return {}, {}
    pred_arrays = _presence(predicted, pred_labels, frames, step_s)
    ref_arrays = _presence(reference, ref_labels, frames, step_s)
    counts = _overlap_counts(pred_arrays, ref_arrays)
    size = max(len(pred_labels), len(ref_labels))
    maximum = max((counter[ref] for counter in counts.values() for ref in ref_labels), default=0)
    cost = [[maximum for _ in range(size)] for _ in range(size)]
    for row, pred in enumerate(pred_labels):
        for column, ref in enumerate(ref_labels):
            cost[row][column] = maximum - counts[pred][ref]
    assignment = _hungarian(cost)
    mapping: dict[str, str] = {}
    for column in range(1, size + 1):
        row = assignment[column]
        if row == 0:
            continue
        pred_index = row - 1
        ref_index = column - 1
        if pred_index >= len(pred_labels) or ref_index >= len(ref_labels):
            continue
        pred = pred_labels[pred_index]
        ref = ref_labels[ref_index]
        if counts[pred][ref] > 0:
            mapping[pred] = ref
    return mapping, counts


def _collar_mask(
    turns: list[dict[str, Any]], frames: int, step_s: float, collar_s: float
) -> bytearray:
    mask = bytearray(frames)
    if collar_s <= 0:
        return mask
    radius = max(0, int(round(collar_s / step_s)))
    for turn in turns:
        for boundary in (turn["start"], turn["end"]):
            center = int(round(boundary / step_s))
            first = max(0, center - radius)
            last = min(frames, center + radius + 1)
            for index in range(first, last):
                mask[index] = 1
    return mask


def evaluate(
    predicted: list[dict[str, Any]],
    reference: list[dict[str, Any]],
    *,
    step_ms: int = 10,
    collar_s: float = 0.25,
) -> dict[str, Any]:
    step_s = max(1, step_ms) / 1000
    end = max([turn["end"] for turn in predicted] + [turn["end"] for turn in reference] + [0.0])
    frames = max(1, int(round(end / step_s)))
    pred_labels = _labels(predicted)
    ref_labels = _labels(reference)
    pred_arrays = _presence(predicted, pred_labels, frames, step_s)
    ref_arrays = _presence(reference, ref_labels, frames, step_s)
    mapping, counts = map_speakers(predicted, reference, step_s, frames)
    collar = _collar_mask(reference, frames, step_s, collar_s)

    missed = false_alarm = confusion = total_ref = both = 0
    overlap_ref = predicted_overlap = excluded = 0
    matrix: Counter[tuple[str, str]] = Counter()
    pred_to_ref = {pred: ref for pred, ref in mapping.items()}
    for index in range(frames):
        if collar[index]:
            excluded += 1
            continue
        pred_speakers = [label for label, array in pred_arrays.items() if array[index]]
        ref_speakers = [label for label, array in ref_arrays.items() if array[index]]
        if not ref_speakers:
            if pred_speakers:
                false_alarm += 1
            continue
        if len(ref_speakers) > 1:
            overlap_ref += 1
            if len(pred_speakers) > 1:
                predicted_overlap += 1
            continue
        total_ref += 1
        ref = ref_speakers[0]
        if not pred_speakers:
            missed += 1
        elif len(pred_speakers) > 1:
            confusion += 1
            predicted_overlap += 1
            matrix[(ref, "+".join(sorted(pred_speakers)))] += 1
        else:
            both += 1
            pred = pred_speakers[0]
            mapped = pred_to_ref.get(pred, pred)
            matrix[(ref, mapped)] += 1
            if mapped != ref:
                confusion += 1

    # Jaccard error rate over the same frames and mapping. Reference speakers
    # with no mapped cluster get a Jaccard of zero.
    jaccards: list[float] = []
    for ref in ref_labels:
        ref_array = ref_arrays[ref]
        predicted_array = bytearray(frames)
        for pred, mapped in pred_to_ref.items():
            if mapped == ref:
                source = pred_arrays[pred]
                for index in range(frames):
                    if source[index] and not collar[index]:
                        predicted_array[index] = 1
        intersection = union = 0
        for index in range(frames):
            if collar[index]:
                continue
            reference_present = bool(ref_array[index])
            predicted_present = bool(predicted_array[index])
            if reference_present or predicted_present:
                union += 1
            if reference_present and predicted_present:
                intersection += 1
        jaccards.append(intersection / union if union else 1.0)

    denominator = max(1, total_ref)
    report = {
        "step_ms": step_ms,
        "collar_s": collar_s,
        "evaluation_region_s": round(frames * step_s, 3),
        "scored_reference_s": round(total_ref * step_s, 3),
        "excluded_collar_s": round(excluded * step_s, 3),
        "overlap_ref_s": round(overlap_ref * step_s, 3),
        "predicted_overlap_s": round(predicted_overlap * step_s, 3),
        "total_reference_s": round(total_ref * step_s, 3),
        "predicted_s": round(sum(turn["end"] - turn["start"] for turn in predicted), 3),
        "mapping": mapping,
        "mapping_method": "hungarian",
        "missed_s": round(missed * step_s, 3),
        "false_alarm_s": round(false_alarm * step_s, 3),
        "confusion_s": round(confusion * step_s, 3),
        "der": round((missed + false_alarm + confusion) / denominator, 6),
        "jer": round(1.0 - (sum(jaccards) / len(jaccards)), 6) if jaccards else None,
        "jer_note": "approximate; frame Jaccard with the same mapping",
        "reference_speakers": len(ref_labels),
        "predicted_speakers": len(pred_labels),
        "raw_confusion": {f"{ref}->{pred}": count for (ref, pred), count in sorted(matrix.items())},
        "compared_frames": both,
        "notes": [
            "overlapped reference speech is reported and excluded from DER",
            "a valid citation is not semantic proof; this tool measures timing only",
        ],
    }
    return report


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
