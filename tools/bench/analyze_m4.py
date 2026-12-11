#!/usr/bin/env python3
"""Consolidate M4 run artifacts into one auditable comparison (M4-E03/E04/E05).

Reads ``benchmarks/m4/<experiment>/<run>/results.jsonl`` + ``summary.json`` and
recomputes the clip-level metrics with the same scorer and bootstrap as the
runner, so the review document does not depend on hand-copied numbers.

It deliberately separates:

- model quality (WER/CER/term recall with paired bootstrap),
- quantisation impact (paired Q4_K - Q8_0 with the pre-declared non-inferiority
  margins),
- runtime (engine id, process mode, load time),
- resources (per-run sampled RSS/PSS, never the cumulative child high-water
  mark),
- wall time and startup overhead.

Output is JSON plus a Markdown summary. It never invents a value: missing data
is ``null`` with a reason.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from typing import Any

BENCH_DIR = Path(__file__).resolve().parent
REPO_ROOT = BENCH_DIR.parents[1]
sys.path.insert(0, str(BENCH_DIR))

import m4  # noqa: E402


def load_run(run_dir: Path) -> dict[str, Any]:
    results_path = run_dir / "results.jsonl"
    summary_path = run_dir / "summary.json"
    if not results_path.is_file():
        raise SystemExit(f"missing {results_path}")
    records = [
        json.loads(line)
        for line in results_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.is_file() else {}
    ok = [r for r in records if r.get("status") == "ok"]
    first = ok[0] if ok else {}
    return {
        "run": run_dir.name,
        "system": first.get("system") or summary.get("system"),
        "engine": first.get("engine"),
        "process_kind": first.get("process_kind"),
        "model": first.get("model"),
        "quant": first.get("quant"),
        "runs": len(records),
        "runs_ok": len(ok),
        "clips": len({r["clip_id"] for r in ok}),
        "wer": summary.get("wer_ci"),
        "cer": summary.get("cer_ci"),
        "term_recall": summary.get("term_recall_ci"),
        "mean_rtf": summary.get("mean_rtf"),
        "weighted_rtf": summary.get("weighted_rtf"),
        "rtfx": summary.get("rtfx"),
        "audio_seconds": summary.get("audio_seconds"),
        "engine_seconds": summary.get("engine_seconds"),
        "wall_seconds": summary.get("wall_seconds"),
        "resources": summary.get("resources"),
        "load_time_s": first.get("load_time_s"),
        "cold_probe": (
            json.loads((run_dir / "cold_probe.json").read_text(encoding="utf-8"))
            if (run_dir / "cold_probe.json").is_file()
            else None
        ),
        "records": records,
    }


def compare_pair(
    candidate: dict[str, Any],
    reference: dict[str, Any],
    *,
    bootstrap: int,
    seed: int,
    wer_margin_pp: float,
    term_margin_pp: float,
) -> dict[str, Any]:
    a = m4.score_samples(candidate["records"])
    b = m4.score_samples(reference["records"])
    out: dict[str, Any] = {
        "candidate": candidate["system"],
        "reference": reference["system"],
        "paired_clips": len({s.clip_id for s in a} & {s.clip_id for s in b}),
    }
    for name, errors_attr, units_attr, margin in (
        ("wer", "errors", "ref_tokens", wer_margin_pp),
        ("cer", "char_errors", "ref_chars", None),
        ("term", "term_missed", "term_expected", term_margin_pp),
    ):
        diff = m4.paired_bootstrap(
            a,
            b,
            resamples=bootstrap,
            rng=random.Random(seed + {"wer": 1, "cer": 2, "term": 3}[name]),
            errors_attr=errors_attr,
            units_attr=units_attr,
        )
        if margin is not None:
            diff["non_inferiority"] = m4.non_inferiority(
                diff,
                margin_pp=margin,
                metric="wer" if name == "wer" else "term_miss_rate",
            )
        out[name] = diff
    return out


def markdown(runs: list[dict[str, Any]], pairs: list[dict[str, Any]]) -> str:
    lines = [
        "| Sistema | Motor | Proceso | Modelo | Cuant. | Clips | WER [IC95] | CER [IC95] | term_recall [IC95] | RTF pond. | RSS pico | RAM libre mín. |",  # noqa: E501
        "|---|---|---|---|---|---:|---|---|---|---:|---:|---:|",
    ]
    for run in sorted(runs, key=lambda r: str(r["system"])):
        wer = run["wer"] or {}
        cer = run["cer"] or {}
        term = run["term_recall"] or {}
        resources = run["resources"] or {}

        def pct(item: dict[str, Any], point_key: str = "point") -> str:
            point = item.get(point_key)
            if point is None:
                return "—"
            low, high = item.get("ci_low"), item.get("ci_high")
            value = f"{point * 100:.2f} %"
            if low is not None and high is not None:
                value += f" [{low * 100:.2f}–{high * 100:.2f}]"
            return value

        def mib(value: Any) -> str:
            return "—" if value is None else f"{value / (1024 * 1024):.0f} MB"

        lines.append(
            "| {system} | {engine} | {process} | {model} | {quant} | {clips} | {wer} | {cer} | {term} | {rtf} | {rss} | {free} |".format(  # noqa: E501
                system=run["system"],
                engine=run["engine"],
                process=run["process_kind"],
                model=run["model"],
                quant=run["quant"],
                clips=run["clips"],
                wer=pct(wer),
                cer=pct(cer),
                term=pct(term),
                rtf="—" if run["weighted_rtf"] is None else f"{run['weighted_rtf']:.4f}",
                rss=mib(resources.get("peak_rss_bytes_max")),
                free=mib(resources.get("min_mem_available_bytes")),
            )
        )
    lines.append("")
    lines.append("| Comparación | Métrica | Diferencia (pp) | IC 95 % | No inferioridad |")
    lines.append("|---|---|---:|---|---|")
    for pair in pairs:
        for metric in ("wer", "cer", "term"):
            item = pair.get(metric) or {}
            point = item.get("point")
            low, high = item.get("ci_low"), item.get("ci_high")
            if point is None:
                diff = "—"
            else:
                diff = f"{point * 100:+.2f}"
            ci = "—" if low is None or high is None else f"[{low * 100:+.2f}, {high * 100:+.2f}]"
            verdict = (item.get("non_inferiority") or {}).get("conclusion", "—")
            lines.append(
                f"| {pair['candidate']} − {pair['reference']} | {metric} | {diff} | {ci} | {verdict} |"  # noqa: E501
            )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Consolidate M4 model comparison runs")
    parser.add_argument("--dir", type=Path, required=True, help="experiment directory")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--bootstrap", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=20261210)
    parser.add_argument("--ni-wer-margin-pp", type=float, default=0.5)
    parser.add_argument("--ni-term-margin-pp", type=float, default=2.0)
    parser.add_argument("--candidate", default="S2")
    parser.add_argument("--reference", default="S1")
    parser.add_argument("--run-contains", default=None)
    parser.add_argument("--exclude-contains", default=None)
    args = parser.parse_args(argv)

    run_dirs = sorted(
        path for path in args.dir.iterdir() if path.is_dir() and (path / "results.jsonl").is_file()
    )
    if args.run_contains:
        run_dirs = [path for path in run_dirs if args.run_contains in path.name]
    if args.exclude_contains:
        run_dirs = [path for path in run_dirs if args.exclude_contains not in path.name]
    runs = [load_run(path) for path in run_dirs]
    # Older runs from different methodology (e.g. the ten-minute soak-era E05)
    # have no system id; they are not part of this comparison.
    runs = [run for run in runs if run.get("system") and run.get("process_kind") is not None]
    by_system = {run["system"]: run for run in runs}
    pairs: list[dict[str, Any]] = []
    if args.candidate in by_system and args.reference in by_system:
        pairs.append(
            compare_pair(
                by_system[args.candidate],
                by_system[args.reference],
                bootstrap=args.bootstrap,
                seed=args.seed,
                wer_margin_pp=args.ni_wer_margin_pp,
                term_margin_pp=args.ni_term_margin_pp,
            )
        )
    payload = {
        "directory": str(args.dir),
        "generated_by": "tools/bench/analyze_m4.py",
        "systems": [
            {key: value for key, value in run.items() if key not in ("records", "cold_probe")}
            for run in runs
        ],
        "cold_probes": {
            run["system"]: run["cold_probe"] for run in runs if run["cold_probe"] is not None
        },
        "pairs": pairs,
    }
    text = markdown(runs, pairs)
    if args.out is not None:
        args.out.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"wrote {args.out}")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
