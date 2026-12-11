#!/usr/bin/env python3
"""Validate the candidate execution profiles in ``deploy/profiles``.

The profiles are operator presets, not application logic. This check keeps them
consistent with the measured M4-A evidence:

- the five axes are present (engine, model, quant in the filename, threads,
  concurrency);
- ``MAX_CONCURRENT_JOBS`` and ``CRISPASR_MAX_CONCURRENCY`` agree;
- the declared total RSS budget covers jobs * measured peak per job;
- no secret or host-specific path is embedded.

It exits non-zero on any mismatch so a docs edit cannot silently drift.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
PROFILE_DIR = REPO_ROOT / "deploy" / "profiles"

# Measured per-run process-tree peaks (MiB) from docs/benchmarks/m4.md.
MEASURED_PER_JOB_MIB = {
    "eco": 584,
    "balanced": 1006,
    "quality-lite": 2431,
    "quality": 4457,
    "benchmark": 1006,
}
# Total process budget, including API/OS headroom. Deliberately generous.
TOTAL_BUDGET_MIB = {
    "eco": 900,
    "balanced": 2400,
    "quality-lite": 3000,
    "quality": 5200,
    "benchmark": 1200,
}
EXPECTED = {
    "eco": {"model": "q4_k", "jobs": 1, "threads": 4},
    "balanced": {"model": "q8_0", "jobs": 2, "threads": 4},
    "quality-lite": {"model": "q4_k", "jobs": 1, "threads": 4},
    "quality": {"model": "q8_0", "jobs": 1, "threads": 4},
    "benchmark": {"model": "q8_0", "jobs": 1, "threads": 4},
}
REQUIRED = {
    "VOXMANCER_ENGINE",
    "VOXMANCER_CRISPASR_MODEL",
    "VOXMANCER_CRISPASR_MODEL_ID",
    "VOXMANCER_CRISPASR_THREADS",
    "VOXMANCER_MAX_CONCURRENT_JOBS",
    "VOXMANCER_CRISPASR_MAX_CONCURRENCY",
}
_ASSIGNMENT = re.compile(r"^(?:export\s+)?([A-Z0-9_]+)=(.*)$")


def parse_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = _ASSIGNMENT.match(line)
        if not match:
            continue
        key, value = match.group(1), match.group(2).strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        values[key] = value
    return values


def check(path: Path) -> dict[str, Any]:
    name = path.stem
    values = parse_env(path)
    errors: list[str] = []
    missing = sorted(REQUIRED - set(values))
    if missing:
        errors.append(f"missing keys: {', '.join(missing)}")
    model = values.get("VOXMANCER_CRISPASR_MODEL", "")
    if "${VOXMANCER_MODELS_DIR}" not in model:
        errors.append("model path must use ${VOXMANCER_MODELS_DIR}")
    expected = EXPECTED.get(name)
    if expected is None:
        errors.append(f"unknown profile name: {name}")
    else:
        if f"-{expected['model']}.gguf" not in model:
            errors.append(
                f"model file does not carry the expected {expected['model']} quantization"
            )
        jobs = int(values.get("VOXMANCER_MAX_CONCURRENT_JOBS", "0") or 0)
        engine_jobs = int(values.get("VOXMANCER_CRISPASR_MAX_CONCURRENCY", "0") or 0)
        threads = int(values.get("VOXMANCER_CRISPASR_THREADS", "0") or 0)
        if jobs != engine_jobs:
            errors.append(f"concurrency mismatch: app={jobs} engine={engine_jobs}")
        if jobs != expected["jobs"]:
            errors.append(f"expected {expected['jobs']} job(s), found {jobs}")
        if threads != expected["threads"]:
            errors.append(f"expected {expected['threads']} thread(s), found {threads}")
        if jobs > 0:
            needed = MEASURED_PER_JOB_MIB[name] * jobs
            budget = TOTAL_BUDGET_MIB[name]
            if needed > budget:
                errors.append(f"budget {budget} MiB < {jobs} x {MEASURED_PER_JOB_MIB[name]} MiB")
    if any(key for key in values if "KEY" in key or "SECRET" in key or "TOKEN" in key):
        errors.append("profile contains a secret-like key")
    return {
        "name": name,
        "path": str(path.relative_to(REPO_ROOT)),
        "ok": not errors,
        "errors": errors,
        "values": {
            "engine": values.get("VOXMANCER_ENGINE"),
            "model": Path(model).name,
            "jobs": values.get("VOXMANCER_MAX_CONCURRENT_JOBS"),
            "engine_jobs": values.get("VOXMANCER_CRISPASR_MAX_CONCURRENCY"),
            "threads": values.get("VOXMANCER_CRISPASR_THREADS"),
        },
        "budget_mib": TOTAL_BUDGET_MIB.get(name),
        "needed_mib": MEASURED_PER_JOB_MIB.get(name, 0)
        * int(values.get("VOXMANCER_MAX_CONCURRENT_JOBS", "0") or 0),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate candidate execution profiles")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    profiles = sorted(PROFILE_DIR.glob("*.env"))
    if not profiles:
        print(f"no profiles under {PROFILE_DIR}")
        return 2
    results = [check(path) for path in profiles]
    failed = [item for item in results if not item["ok"]]
    if args.json:
        print(json.dumps({"profiles": results, "ok": not failed}, indent=2))
    else:
        for item in results:
            status = "ok" if item["ok"] else "FAIL"
            print(
                f"{status:4} {item['name']:12} jobs={item['values']['jobs']} "
                f"threads={item['values']['threads']} model={item['values']['model']}"
            )
            for error in item["errors"]:
                print(f"     - {error}")
        print(f"{len(results) - len(failed)}/{len(results)} profiles valid")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
