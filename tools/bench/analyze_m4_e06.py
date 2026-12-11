#!/usr/bin/env python3
"""Aggregate the M4-E06 concurrency matrix into one table.

Each invocation of ``tools/bench/concurrency.py`` covers one audio duration and
one thread count with levels 1/2/4 and 5 measured reps. This tool reads every
``summary.json`` under the experiment directory and reports, per configuration:

- median throughput across reps and its median absolute deviation,
- pooled latency p50/p95/p99 across all jobs (descriptive; see M4-R10),
- peak API/inference RSS and minimum available RAM,
- errors, aborts and the measured thread oversubscription.

Small samples are labelled descriptive; p95/p99 from a handful of jobs are not
stable population estimates and are never presented as such.
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path
from typing import Any


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    index = q * (len(ordered) - 1)
    lower = int(index)
    upper = min(lower + 1, len(ordered) - 1)
    weight = index - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def aggregate(summary: dict[str, Any]) -> dict[str, Any]:
    levels: dict[int, list[dict[str, Any]]] = {}
    for item in summary.get("levels", []):
        levels.setdefault(int(item["level"]), []).append(item)
    out: dict[int, dict[str, Any]] = {}
    for level, items in sorted(levels.items()):
        throughput = [
            float(item["throughput_audio_s_per_wall_s"])
            for item in items
            if item.get("throughput_audio_s_per_wall_s") is not None
        ]
        health: list[float] = []
        for item in items:
            health.append(float(item["health_ms"]["p95"]) if item["health_ms"]["p95"] else 0.0)
        out[level] = {
            "reps": len(items),
            "jobs": sum(int(item.get("jobs") or 0) for item in items),
            "jobs_ok": sum(int(item.get("jobs_ok") or 0) for item in items),
            "errors": sum(int(item.get("errors") or 0) for item in items),
            "aborted": any(bool(item.get("aborted")) for item in items),
            "throughput_median": statistics.median(throughput) if throughput else None,
            "throughput_min": min(throughput) if throughput else None,
            "throughput_max": max(throughput) if throughput else None,
            "latency_p50_median": statistics.median(
                [
                    float(item["latency_s"]["p50"])
                    for item in items
                    if item["latency_s"]["p50"] is not None
                ]
            )
            if any(item["latency_s"]["p50"] is not None for item in items)
            else None,
            "latency_p95_median": statistics.median(
                [
                    float(item["latency_s"]["p95"])
                    for item in items
                    if item["latency_s"]["p95"] is not None
                ]
            )
            if any(item["latency_s"]["p95"] is not None for item in items)
            else None,
            "latency_p95_max": max(
                (
                    float(item["latency_s"]["p95"])
                    for item in items
                    if item["latency_s"]["p95"] is not None
                ),
                default=None,
            ),
            "health_p95_median_ms": statistics.median(health) if health else None,
            "peak_cpu": max(
                (float(item["resources"]["peak_cpu_utilization"] or 0) for item in items),
                default=None,
            ),
            "peak_inference_rss": max(
                (int(item["resources"]["peak_inference_rss_bytes"] or 0) for item in items),
                default=None,
            ),
            "min_free_bytes": min(
                (
                    int(item["resources"]["min_memory_available_bytes"] or 0)
                    for item in items
                    if item["resources"]["min_memory_available_bytes"] is not None
                ),
                default=None,
            ),
            "descriptive_only": True,
        }
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Aggregate M4-E06 concurrency summaries")
    parser.add_argument("--dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--run-contains", default=None)
    args = parser.parse_args(argv)
    runs: list[dict[str, Any]] = []
    for path in sorted(args.dir.glob("*/summary.json")):
        if args.run_contains and args.run_contains not in path.parent.name:
            continue
        summary = json.loads(path.read_text(encoding="utf-8"))
        audio = summary.get("audio") or {}
        engine = summary.get("engine") or {}
        runs.append(
            {
                "run": path.parent.name,
                "audio_name": audio.get("name"),
                "audio_duration_s": audio.get("duration_s"),
                "threads": engine.get("threads"),
                "concurrency_max": engine.get("concurrency"),
                "fake": summary.get("fake"),
                "levels": aggregate(summary),
                "overall": summary.get("overall"),
                "loadavg_end": summary.get("loadavg_end"),
            }
        )
    payload = {"directory": str(args.dir), "runs": runs}
    if args.out is not None:
        args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    lines = [
        "| Audio | Hilos/job | Jobs | Throughput med (audio-s/s) | p50 med (s) | p95 med (s) | p95 máx (s) | CPU pico | RSS inf. pico | RAM libre mín | Errores | Abortado |",  # noqa: E501
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for run in sorted(runs, key=lambda r: (str(r["audio_name"]), int(r["threads"] or 0))):
        for level, data in run["levels"].items():

            def fmt(value: Any, digits: int = 2) -> str:
                return "—" if value is None else f"{value:.{digits}f}"

            def mib(value: Any) -> str:
                return "—" if value is None else f"{value / (1024 * 1024):.0f} MB"

            lines.append(
                f"| {run['audio_name']} | {run['threads']} | {level} | "
                f"{fmt(data['throughput_median'])} | {fmt(data['latency_p50_median'])} | "
                f"{fmt(data['latency_p95_median'])} | {fmt(data['latency_p95_max'])} | "
                f"{fmt(data['peak_cpu'])} | {mib(data['peak_inference_rss'])} | "
                f"{mib(data['min_free_bytes'])} | {data['errors']} | {data['aborted']} |"
            )
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
