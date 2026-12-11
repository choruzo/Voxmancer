#!/usr/bin/env python3
"""Host fingerprint for keeping benchmark results separable (M4-R16).

The target server (Ryzen 9 9900X / 32 GiB / Radeon AI PRO R9700) must not be
mixed with this 11 GiB CPU-only host. This tool records what a machine actually
is before any benchmark runs:

- CPU model, topology and ISA flags (including AVX-512);
- kernel, OS, Python, ffmpeg/ffprobe and repository commit;
- total memory and current availability;
- the Voxmancer GPU provider snapshot and, when the tools are already installed,
  ``rocminfo``/``vulkaninfo``/``clinfo``/``nvidia-smi`` summaries.

It installs nothing and changes nothing. A detected GPU is *not* a validated
acceleration path: ``gpu_acceleration_validated`` stays ``false`` until M4-B
runs the real tests. Missing tools are recorded as unavailable with a reason.

Usage::

    .venv/bin/python tools/bench/host_probe.py \
      --host-id current-7730u --out docs/benchmarks/hosts/current-7730u.json

    .venv/bin/python tools/bench/host_probe.py --host-id target-9900x-r9700 --cpu-only
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

BENCH_DIR = Path(__file__).resolve().parent
REPO_ROOT = BENCH_DIR.parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from voxmancer.gpu import detect_gpu_provider  # noqa: E402


def _run(command: list[str], *, timeout: float = 5.0) -> dict[str, Any]:
    executable = shutil.which(command[0])
    if executable is None:
        return {"available": False, "reason": "not_installed"}
    try:
        completed = subprocess.run(
            [executable, *command[1:]],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
    return {
        "available": True,
        "returncode": completed.returncode,
        "stdout_tail": "\n".join((completed.stdout or "").strip().splitlines()[-12:]),
        "stderr_tail": "\n".join((completed.stderr or "").strip().splitlines()[-4:]),
    }


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _cpu_info() -> dict[str, Any]:
    lscpu = _read(Path("/proc/cpuinfo")) or ""
    model = None
    for line in lscpu.splitlines():
        if line.lower().startswith("model name"):
            model = line.split(":", 1)[1].strip()
            break
    flags = ""
    for line in lscpu.splitlines():
        if line.lower().startswith("flags"):
            flags = line.split(":", 1)[1].strip()
            break
    flag_set = set(flags.split())
    return {
        "model": model,
        "logical_cpus": os.cpu_count(),
        "flags_of_interest": {
            "avx2": "avx2" in flag_set,
            "avx512f": "avx512f" in flag_set,
            "avx512_bf16": "avx512_bf16" in flag_set,
            "avx512_vnni": "avx512_vnni" in flag_set,
            "amx_tile": "amx_tile" in flag_set,
            "fma": "fma" in flag_set,
        },
        "lscpu_json": _run(["lscpu", "-J"], timeout=5.0),
    }


def _memory() -> dict[str, Any]:
    text = _read(Path("/proc/meminfo")) or ""
    values: dict[str, int] = {}
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        parts = rest.split()
        if not parts:
            continue
        try:
            values[name.strip()] = int(parts[0]) * 1024
        except ValueError:
            continue
    return {
        "total_bytes": values.get("MemTotal"),
        "available_bytes": values.get("MemAvailable"),
        "swap_total_bytes": values.get("SwapTotal"),
    }


def _os_release() -> dict[str, str]:
    text = _read(Path("/etc/os-release")) or ""
    values: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, rest = line.partition("=")
        if sep:
            values[key] = rest.strip().strip('"')
    return {
        "name": values.get("PRETTY_NAME", platform.platform()),
        "kernel": platform.release(),
        "python": platform.python_version(),
    }


def _commit() -> str | None:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return completed.stdout.strip() or None


def _gpu_snapshot() -> dict[str, Any]:
    try:
        provider = detect_gpu_provider()
        snapshot = provider.snapshot()
    except Exception as exc:  # noqa: BLE001 - a probe must report, not crash
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
    if hasattr(snapshot, "vendor"):
        return {
            "available": True,
            "vendor": snapshot.vendor,
            "device": snapshot.device,
            "memory_total_bytes": getattr(snapshot, "memory_total_bytes", None),
            "source": getattr(snapshot, "source", None),
        }
    return {
        "available": False,
        "vendor": getattr(snapshot, "vendor", None),
        "reason": getattr(snapshot, "reason", "unavailable"),
        "detail": getattr(snapshot, "detail", None),
    }


def _tool_versions() -> dict[str, Any]:
    output: dict[str, Any] = {}
    for tool in ("ffmpeg", "ffprobe"):
        path = shutil.which(tool)
        if path is None:
            output[tool] = {"available": False, "reason": "not_installed"}
            continue
        try:
            completed = subprocess.run(
                [path, "-version"], capture_output=True, text=True, timeout=5, check=False
            )
            output[tool] = {
                "available": True,
                "version": (completed.stdout or "").splitlines()[0] if completed.stdout else None,
            }
        except (OSError, subprocess.TimeoutExpired) as exc:
            output[tool] = {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
    return output


def slug(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return cleaned or "host"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Record a host fingerprint for M4 benchmarks")
    parser.add_argument("--host-id", default=None)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument(
        "--cpu-only",
        action="store_true",
        help="assert that this run is CPU-bound and does not validate GPU acceleration",
    )
    args = parser.parse_args(argv)

    cpu = _cpu_info()
    host_id = args.host_id or slug(cpu.get("model") or platform.node())
    payload = {
        "host_id": host_id,
        "captured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "cpu": cpu,
        "memory": _memory(),
        "os": _os_release(),
        "repo_commit": _commit(),
        "tools": _tool_versions(),
        "gpu": {
            "voxmancer_provider": _gpu_snapshot(),
            "rocminfo": _run(["rocminfo"]),
            "vulkaninfo": _run(["vulkaninfo", "--summary"]),
            "clinfo": _run(["clinfo", "--raw"]),
            "nvidia_smi": _run(["nvidia-smi", "-L"]),
        },
        "gpu_acceleration_validated": False,
        "cpu_only_asserted": bool(args.cpu_only),
        "notes": [
            "A detected GPU is not a validated acceleration path.",
            "Set gpu_acceleration_validated only from an M4-B run on this host.",
            "Keep results separated by host_id; never pool CPU and GPU numbers.",
        ],
    }
    out = args.out or REPO_ROOT / "benchmarks" / "m4" / "hosts" / f"{host_id}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {"host_id": host_id, "out": str(out), "gpu": payload["gpu"]["voxmancer_provider"]},
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
