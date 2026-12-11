#!/usr/bin/env python3
"""Redact host-specific absolute paths from versioned evidence JSON.

Raw run artifacts stay on the host; the copies in ``docs/benchmarks/m4/runs``
must not leak usernames or home directories into the Git history. This tool
rewrites known prefixes to placeholders and leaves every other value intact.

Usage:
  tools/bench/sanitize_evidence.py docs/benchmarks/m4/runs docs/benchmarks/m4/models_manifest.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

HOME = str(Path.home())
REPLACEMENTS = (
    (f"{HOME}/Documentos/Voxmancer", "<repo>"),
    (f"{HOME}/models/voxmancer", "<models>"),
    (f"{HOME}/.cache/huggingface/hub", "<hf-cache>"),
    ("/tmp/opencode/voxmancer-m4", "<dataset>"),
    ("/tmp/opencode/voxmancer-m1", "<crispasr>"),
    ("/tmp/opencode", "<tmp>"),
    (HOME, "<home>"),
    ("/tmp/voxmancer-", "<tmp>/voxmancer-"),
)


def redact(value: Any) -> Any:
    if isinstance(value, str):
        for old, new in REPLACEMENTS:
            value = value.replace(old, new)
        return value
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, dict):
        return {key: redact(item) for key, item in value.items()}
    return value


def sanitize_file(path: Path) -> None:
    payload = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(
        json.dumps(redact(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Redact host paths from evidence JSON")
    parser.add_argument("paths", type=Path, nargs="+")
    args = parser.parse_args(argv)
    count = 0
    for root in args.paths:
        files = root.rglob("*.json") if root.is_dir() else [root]
        for path in files:
            sanitize_file(path)
            count += 1
    print(f"sanitized {count} JSON file(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
