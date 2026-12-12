#!/usr/bin/env python3
"""Reference-based evaluation of an LLM summary artifact (M6.6).

This tool never treats another LLM as the judge. It computes only verifiable
signals from the analysis artifact, the transcript and a human-written reference:

- schema/citation validity and traceability (automatic);
- decision coverage and omissions against reference decisions;
- owner and date precision/recall, counting invented values as errors;
- unsupported claims (items with no valid citation);
- lexical support of each cited item (a signal, not semantic truth).

Human review is a separate input (``--human``); without it the report says
``human_review_required=true`` and does not claim quality.

Usage:
    python tools/bench/m6_summary_eval.py analysis.json result.json \
        --reference reference.json --human human.json --out report.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

_WORD = re.compile(r"\w+", re.UNICODE)


def normalize(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(_WORD.findall(stripped))


def tokens(value: str) -> set[str]:
    return set(normalize(value).split())


def overlap(left: str, right: str) -> float:
    a, b = tokens(left), tokens(right)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def analysis_result(artifact: dict[str, Any]) -> dict[str, Any]:
    if "result" in artifact and isinstance(artifact["result"], dict):
        result = artifact["result"]
        if "result" in result and isinstance(result["result"], dict):
            return result["result"]
        return result
    return artifact


def segment_texts(result_doc: dict[str, Any]) -> dict[int, str]:
    texts: dict[int, str] = {}
    for index, segment in enumerate(result_doc.get("segments", [])):
        key = segment.get("index", index)
        texts[int(key)] = str(segment.get("text", ""))
    return texts


def valid_ids(item: dict[str, Any], texts: dict[int, str]) -> list[int]:
    ids = item.get("segment_ids") or []
    return [int(value) for value in ids if int(value) in texts]


def match_items(
    outputs: list[dict[str, Any]],
    references: list[dict[str, Any]],
    text_key: str,
    *,
    threshold: float = 0.5,
) -> dict[str, Any]:
    matched_pairs: list[tuple[int, int]] = []
    unmatched: list[int] = []
    used: set[int] = set()
    for ref_index, reference in enumerate(references):
        best_index = -1
        best_score = 0.0
        for out_index, output in enumerate(outputs):
            if out_index in used:
                continue
            score = overlap(str(output.get(text_key, "")), str(reference.get(text_key, "")))
            if score > best_score:
                best_score = score
                best_index = out_index
        if best_index >= 0 and best_score >= threshold:
            matched_pairs.append((ref_index, best_index))
            used.add(best_index)
        else:
            unmatched.append(ref_index)
    return {
        "matched": matched_pairs,
        "unmatched_reference": unmatched,
        "unmatched_output": [i for i in range(len(outputs)) if i not in used],
    }


def field_report(
    outputs: list[dict[str, Any]],
    references: list[dict[str, Any]],
    *,
    output_key: str,
    reference_key: str,
    text_key: str,
) -> dict[str, Any]:
    match = match_items(outputs, references, text_key)
    correct = 0
    invented = 0
    wrong = 0
    for ref_index, out_index in match["matched"]:
        ref_value = references[ref_index].get(reference_key)
        out_value = outputs[out_index].get(output_key)
        if normalize(str(ref_value or "")) == normalize(str(out_value or "")):
            correct += 1
        elif ref_value is None and out_value is not None:
            invented += 1
        else:
            wrong += 1
    # Outputs with no reference counterpart carrying a value are false positives.
    for out_index in match["unmatched_output"]:
        if outputs[out_index].get(output_key) is not None:
            invented += 1
    total_ref = len(references)
    return {
        "reference": total_ref,
        "correct": correct,
        "wrong": wrong,
        "invented": invented,
        "recall": (correct / total_ref) if total_ref else None,
        "precision": (
            correct / (correct + wrong + invented) if (correct + wrong + invented) else None
        ),
        "unmatched_reference": match["unmatched_reference"],
    }


def evaluate(
    artifact: dict[str, Any],
    result_doc: dict[str, Any],
    reference: dict[str, Any],
    human: dict[str, Any] | None = None,
) -> dict[str, Any]:
    result = analysis_result(artifact)
    texts = segment_texts(result_doc)
    decisions = result.get("decisions") or []
    actions = result.get("action_items") or []
    topics = result.get("topics") or []
    questions = result.get("open_questions") or []

    all_items = [*decisions, *actions, *topics, *questions]
    with_citations = [item for item in all_items if valid_ids(item, texts)]
    citation_valid = 0
    citation_total = 0
    support_scores: list[float] = []
    for item in all_items:
        raw_ids = item.get("segment_ids") or []
        citation_total += len(raw_ids)
        citation_valid += len(valid_ids(item, texts))
        ids = valid_ids(item, texts)
        if ids:
            cited = " ".join(texts[index] for index in ids)
            support_scores.append(
                overlap(
                    str(item.get("text") or item.get("summary") or item.get("task") or ""),
                    cited,
                )
            )

    reference_decisions = reference.get("decisions") or []
    reference_actions = reference.get("actions") or []
    decision_match = match_items(decisions, reference_decisions, "text")
    action_match = match_items(actions, reference_actions, "task")

    action_field = field_report(
        actions,
        reference_actions,
        output_key="owner",
        reference_key="owner",
        text_key="task",
    )
    date_field = field_report(
        actions,
        reference_actions,
        output_key="due_date",
        reference_key="due_date",
        text_key="task",
    )

    report: dict[str, Any] = {
        "schema": {
            "decisions": len(decisions),
            "actions": len(actions),
            "topics": len(topics),
            "questions": len(questions),
        },
        "traceability": {
            "items": len(all_items),
            "items_with_valid_citation": len(with_citations),
            "ratio": (len(with_citations) / len(all_items)) if all_items else None,
            "citation_ids": citation_total,
            "valid_citation_ids": citation_valid,
            "unsupported_items": len(all_items) - len(with_citations),
        },
        "coverage": {
            "decisions_reference": len(reference_decisions),
            "decisions_covered": len(decision_match["matched"]),
            "decisions_omitted": len(decision_match["unmatched_reference"]),
            "actions_reference": len(reference_actions),
            "actions_covered": len(action_match["matched"]),
            "actions_omitted": len(action_match["unmatched_reference"]),
        },
        "owners": action_field,
        "dates": date_field,
        "lexical_support": {
            "items": len(support_scores),
            "mean_overlap": (sum(support_scores) / len(support_scores)) if support_scores else None,
            "note": "señal léxica automática; no mide fidelidad semántica",
        },
    }
    if human is not None:
        verdicts = human.get("items") or []
        passed = sum(1 for item in verdicts if item.get("verdict") == "supported")
        failed = sum(1 for item in verdicts if item.get("verdict") == "unsupported")
        report["human_review"] = {
            "items": len(verdicts),
            "supported": passed,
            "unsupported": failed,
            "other": len(verdicts) - passed - failed,
        }
        report["human_review_required"] = False
    else:
        report["human_review"] = None
        report["human_review_required"] = True
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", type=Path, help="analysis artifact JSON")
    parser.add_argument("result", type=Path, help="transcript result JSON (segments)")
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--human", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    report = evaluate(
        load_json(args.artifact),
        load_json(args.result),
        load_json(args.reference),
        load_json(args.human) if args.human else None,
    )
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        args.out.write_text(payload, encoding="utf-8")
    else:
        sys.stdout.write(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
