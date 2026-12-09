#!/usr/bin/env python3
"""Export the versioned OpenAPI document to docs/openapi.json."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voxmancer.api.app import create_app  # noqa: E402
from voxmancer.settings import Settings  # noqa: E402


def main() -> int:
    settings = Settings(test_mode=True, allow_fake_engine=True, engine="fake")
    app = create_app(settings)
    schema = app.openapi()
    target = ROOT / "docs" / "openapi.json"
    target.write_text(json.dumps(schema, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
