#!/usr/bin/env python3
"""Technical complements to WER/CER (M4-E05 / Q-14).

WER and term recall alone do not say whether a *command* or an *IP/version* is
exactly right. This tool reports, on the same manifest and results as the M4
runner:

- ``command_exact``: fraction of clips in the ``linux-commands`` category whose
  curated command terms all survive exactly (same normalizer as the scorer).
- ``ip_version_exact``: same for ``network-ip-version`` clips.
- ``term_precision``: technical terms present in the hypothesis divided by all
  glossary terms the hypothesis emitted; false technical terms lower it.
- ``substitutions``: replacement edits where the reference token is a glossary
  term, a version-like token or an IP-like token, with counts and examples.

All values are computed from the JSONL; nothing is invented. If a category has
no clips, its metric is ``null`` with ``n=0``.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

BENCH_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BENCH_DIR))

from scoring import normalize  # noqa: E402
from term_recall import clip_recall, load_manifest  # noqa: E402

IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
VERSION_RE = re.compile(r"\b\d+(?:\.\d+){1,3}\b")


def first_ok(results_path: Path, system: str | None = None) -> dict[str, dict[str, Any]]:
    first: dict[str, dict[str, Any]] = {}
    for line in results_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("status") != "ok":
            continue
        if system is not None and row.get("system") != system:
            continue
        first.setdefault(str(row["clip_id"]), row)
    return first


def _is_technical_token(token: str, glossary: set[str]) -> bool:
    return (
        token in glossary
        or token.isdigit()
        or bool(IP_RE.fullmatch(token))
        or bool(VERSION_RE.fullmatch(token))
    )


def analyze(
    manifest: dict[str, dict[str, Any]],
    results: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    category_totals: Counter[str] = Counter()
    category_exact: Counter[str] = Counter()
    total_terms = 0
    present_terms = 0
    emitted_terms = 0
    false_terms = 0
    substitutions: Counter[tuple[str, str]] = Counter()
    examples: list[dict[str, Any]] = []
    per_clip: list[dict[str, Any]] = []

    for clip_id, row in sorted(results.items()):
        clip = manifest.get(clip_id)
        if clip is None:
            continue
        terms = [str(term) for term in clip.get("terms") or []]
        glossary = {normalize(term) for term in terms if normalize(term)}
        glossary_tokens = {token for entry in glossary for token in entry.split()}
        reference = normalize(str(row.get("reference") or ""))
        hypothesis = normalize(str(row.get("text") or ""))
        present, expected, _, missing = clip_recall(terms, hypothesis)
        total_terms += expected
        present_terms += present

        ref_tokens = reference.split()
        hyp_tokens = hypothesis.split()
        ref_token_set = set(ref_tokens)
        # False technical terms: glossary/technical tokens in the hypothesis
        # that the reference never contains.
        hyp_tech = [token for token in hyp_tokens if _is_technical_token(token, glossary_tokens)]
        emitted_terms += len(hyp_tech)
        false_here = [token for token in hyp_tech if token not in ref_token_set]
        false_terms += len(false_here)

        matcher = SequenceMatcher(a=ref_tokens, b=hyp_tokens, autojunk=False)
        clip_subs: list[dict[str, str]] = []
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag != "replace":
                continue
            for ref_token, hyp_token in zip(ref_tokens[i1:i2], hyp_tokens[j1:j2], strict=False):
                if _is_technical_token(ref_token, glossary_tokens):
                    substitutions[(ref_token, hyp_token)] += 1
                    clip_subs.append({"reference": ref_token, "hypothesis": hyp_token})
        if clip_subs and len(examples) < 50:
            examples.append({"clip_id": clip_id, "substitutions": clip_subs[:10]})

        category = str(clip.get("category") or "unknown")
        category_totals[category] += 1
        if expected and present == expected:
            category_exact[category] += 1
        per_clip.append(
            {
                "clip_id": clip_id,
                "category": category,
                "terms": expected,
                "present": present,
                "missing": missing,
                "false_technical_terms": false_here,
                "substitutions": clip_subs,
            }
        )

    def category_metric(category: str) -> dict[str, Any]:
        n = category_totals.get(category, 0)
        exact = category_exact.get(category, 0)
        return {
            "n": n,
            "exact": exact,
            "exact_rate": exact / n if n else None,
        }

    return {
        "clips": len(per_clip),
        # Precision counts correct curated terms against everything technical
        # the model emitted: correct terms plus spurious technical tokens.
        "term_precision": (
            present_terms / (present_terms + false_terms) if (present_terms + false_terms) else None
        ),
        "term_recall": present_terms / total_terms if total_terms else None,
        "command_exact": category_metric("linux-commands"),
        "ip_version_exact": category_metric("network-ip-version"),
        "substitution_count": sum(substitutions.values()),
        "top_substitutions": [
            {"reference": ref, "hypothesis": hyp, "count": count}
            for (ref, hyp), count in substitutions.most_common(20)
        ],
        "examples": examples,
        "per_clip": per_clip,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Technical metrics beyond WER/CER")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--system", default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    payload = analyze(
        load_manifest(args.manifest),
        first_ok(args.results, args.system),
    )
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if args.out is None:
        print(text, end="")
    else:
        args.out.write_text(text, encoding="utf-8")
        print(
            f"{payload['clips']} clips, term_precision={payload['term_precision']}, "
            f"command_exact={payload['command_exact']['exact_rate']} -> {args.out}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
