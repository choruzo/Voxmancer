from __future__ import annotations

import sys
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parents[2] / "tools" / "bench"
sys.path.insert(0, str(BENCH_DIR))

import tech_metrics  # noqa: E402


def test_command_and_ip_exactness_and_precision() -> None:
    manifest = {
        "c1": {
            "clip_id": "c1",
            "category": "linux-commands",
            "terms": ["systemctl restart nginx", "8080"],
        },
        "c2": {
            "clip_id": "c2",
            "category": "network-ip-version",
            "terms": ["192.168.1.10"],
        },
    }
    results = {
        "c1": {
            "clip_id": "c1",
            "reference": "ejecuta systemctl restart nginx en el puerto 8080",
            "text": "ejecuta system control restart nginx en el puerto 8080",
            "status": "ok",
        },
        "c2": {
            "clip_id": "c2",
            "reference": "la ip es 192.168.1.10",
            "text": "la ip es 192.168.1.10",
            "status": "ok",
        },
    }
    payload = tech_metrics.analyze(manifest, results)
    assert payload["clips"] == 2
    assert payload["command_exact"]["n"] == 1
    assert payload["command_exact"]["exact_rate"] == 0.0
    assert payload["ip_version_exact"]["exact_rate"] == 1.0
    assert payload["term_recall"] is not None
    assert payload["substitution_count"] >= 1
    assert any(item["reference"] == "systemctl" for item in payload["top_substitutions"])
