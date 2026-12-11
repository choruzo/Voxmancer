#!/usr/bin/env python3
"""Build a lightweight evidence index for M4-A.

Hashes only small, auditable artifacts (manifests, fingerprints, summaries,
analysis files). Weights, audio and raw JSONL stay out of Git; their location and
the per-run SHA-256 in the fingerprint are enough to audit a result.

Usage:
  tools/bench/evidence_index.py --root docs/benchmarks/m4 \
    --out docs/benchmarks/m4/evidence_index.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PATTERNS = (
    "*manifest.json",
    "*manifest.jsonl",
    "manifest.json",
    "fingerprint.json",
    "summary.json",
    "analysis*.json",
    "*-summary.json",
    "*compare*.json",
    "vad-*.json",
    "empty-segments*.json",
    "cold_probe.json",
    "models_manifest.json",
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M4-A evidence index")
    parser.add_argument("--root", type=Path, action="append", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--include-raw",
        action="store_true",
        help="also hash results.jsonl/samples.jsonl (large, usually outside git)",
    )
    args = parser.parse_args(argv)

    files: set[Path] = set()
    for root in args.root:
        for pattern in PATTERNS:
            files.update(root.rglob(pattern))
        if args.include_raw:
            files.update(root.rglob("results.jsonl"))
            files.update(root.rglob("samples.jsonl"))
    entries: list[dict[str, Any]] = []
    for path in sorted(files):
        if path == args.out or path.name == args.out.name:
            continue
        entries.append(
            {
                "path": str(path),
                "bytes": path.stat().st_size,
                "sha256": sha256_file(path),
            }
        )
    payload = {
        "generated_at": datetime.now(UTC).isoformat(),
        "roots": [str(root) for root in args.root],
        "note": (
            "Hashes of small audit artifacts. Model weights, audio and raw JSONL are "
            "host-local and identified by the fingerprints and manifests."
        ),
        "files": entries,
    }
    args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(entries)} artifacts -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
