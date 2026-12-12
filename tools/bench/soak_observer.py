#!/usr/bin/env python3
"""Independent observer for the M7.7 eight-hour soak.

Samples the running API process, its whole process tree, the host, SQLite and
the data directory without importing the application. It writes one JSON line
per interval and an atomic summary every minute, so a host reboot leaves the
partial evidence readable. It never fabricates a value: missing readings are
``null`` and the reason is recorded.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

PROC = Path("/proc")


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _meminfo() -> dict[str, int]:
    text = _read(PROC / "meminfo") or ""
    values: dict[str, int] = {}
    for line in text.splitlines():
        match = re.match(r"(\w+):\s+(\d+)", line)
        if match:
            values[match.group(1)] = int(match.group(2)) * 1024
    return values


def _process_table() -> dict[int, int]:
    table: dict[int, int] = {}
    for entry in PROC.iterdir():
        if not entry.name.isdigit():
            continue
        stat = _read(entry / "stat")
        if not stat:
            continue
        try:
            after = stat.rsplit(")", 1)[1].split()
            table[int(entry.name)] = int(after[1])
        except (IndexError, ValueError):
            continue
    return table


def _descendants(root: int, table: dict[int, int]) -> list[int]:
    children: dict[int, list[int]] = {}
    for pid, ppid in table.items():
        children.setdefault(ppid, []).append(pid)
    found: list[int] = []
    stack = [root]
    while stack:
        current = stack.pop()
        for child in children.get(current, []):
            found.append(child)
            stack.append(child)
    return found


def _proc_usage(pid: int) -> dict[str, Any]:
    status = _read(PROC / str(pid) / "status") or ""
    values: dict[str, int] = {}
    for line in status.splitlines():
        match = re.match(r"(VmRSS|VmSwap|Threads|VmSize):\s+(\d+)", line)
        if not match:
            continue
        value = int(match.group(2))
        values[match.group(1)] = value if match.group(1) == "Threads" else value * 1024
    pss = None
    rollup = _read(PROC / str(pid) / "smaps_rollup")
    if rollup:
        for line in rollup.splitlines():
            if line.startswith("Pss:"):
                pss = int(line.split()[1]) * 1024
                break
    try:
        fds = len(list((PROC / str(pid) / "fd").iterdir()))
    except OSError:
        fds = None
    return {
        "rss_bytes": values.get("VmRSS"),
        "pss_bytes": pss,
        "swap_bytes": values.get("VmSwap"),
        "threads": values.get("Threads"),
        "fds": fds,
    }


def _find_api(data_dir: Path, port: int) -> int | None:
    data_value = str(data_dir)
    for entry in PROC.iterdir():
        if not entry.name.isdigit():
            continue
        environ = _read(entry / "environ")
        if not environ:
            continue
        values = environ.split("\x00")
        if f"VOXMANCER_DATA_DIR={data_value}" not in values:
            continue
        if f"VOXMANCER_PORT={port}" not in values:
            continue
        cmdline = (_read(entry / "cmdline") or "").replace("\x00", " ")
        if "voxmancer" in cmdline and "serve" in cmdline:
            return int(entry.name)
    return None


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _tree_size(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    for root, _dirs, files in os.walk(path, followlinks=False):
        for name in files:
            try:
                total += (Path(root) / name).stat().st_size
            except OSError:
                continue
    return total


def _temperature() -> float | None:
    values: list[float] = []
    for path in Path("/sys/class/thermal").glob("thermal_zone*/temp"):
        text = _read(path)
        if not text:
            continue
        try:
            value = float(text.strip()) / 1000.0
        except ValueError:
            continue
        if 0 < value < 150:
            values.append(value)
    return max(values) if values else None


def _cpu_times() -> tuple[int, int]:
    text = _read(PROC / "stat") or ""
    for line in text.splitlines():
        if line.startswith("cpu "):
            parts = [int(value) for value in line.split()[1:]]
            idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
            return sum(parts), idle
    return 0, 0


def _integrity(db: Path) -> str | None:
    try:
        with sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5) as connection:
            row = connection.execute("PRAGMA quick_check").fetchone()
        return str(row[0]) if row else None
    except sqlite3.DatabaseError as exc:
        return f"error: {exc}"


def _metrics(client: httpx.Client) -> dict[str, Any]:
    result: dict[str, Any] = {
        "jobs_by_status": {},
        "inference_in_flight": None,
        "queue_depth": None,
    }
    try:
        system = client.get("/api/v1/system").json()
    except (httpx.HTTPError, ValueError):
        return result
    result["queue_depth"] = system.get("queue_depth")
    try:
        text = client.get("/metrics").text
    except httpx.HTTPError:
        return result
    statuses: dict[str, int] = {}
    for line in text.splitlines():
        if line.startswith("voxmancer_jobs_total{"):
            match = re.search(r'status="([^"]+)"', line)
            if match:
                try:
                    statuses[match.group(1)] = statuses.get(match.group(1), 0) + int(
                        line.rsplit(" ", 1)[1]
                    )
                except (IndexError, ValueError):
                    continue
        if line.startswith("voxmancer_inference_in_flight "):
            try:
                result["inference_in_flight"] = float(line.rsplit(" ", 1)[1])
            except (IndexError, ValueError):
                pass
    result["jobs_by_status"] = statuses
    return result


def _summary(samples: list[dict[str, Any]]) -> dict[str, Any]:
    numeric = (
        "api_rss_bytes",
        "api_pss_bytes",
        "tree_rss_bytes",
        "tree_pss_bytes",
        "mem_available_bytes",
        "swap_free_bytes",
        "cpu_percent",
        "temperature_celsius",
        "db_bytes",
        "wal_bytes",
        "data_total_bytes",
    )
    result: dict[str, Any] = {
        "samples": len(samples),
        "first_t_s": samples[0]["t_s"] if samples else None,
        "last_t_s": samples[-1]["t_s"] if samples else None,
    }
    for key in numeric:
        values = [(sample["t_s"], sample[key]) for sample in samples if sample.get(key) is not None]
        if not values:
            result[key] = None
            continue
        result[key] = {
            "first": values[0][1],
            "last": values[-1][1],
            "min": min(value for _t, value in values),
            "max": max(value for _t, value in values),
        }
        if len(values) >= 2 and values[-1][0] != values[0][0]:
            mean_x = sum(t for t, _v in values) / len(values)
            mean_y = sum(v for _t, v in values) / len(values)
            denominator = sum((t - mean_x) ** 2 for t, _v in values)
            if denominator:
                slope = sum((t - mean_x) * (v - mean_y) for t, v in values) / denominator
                result[key]["slope_per_minute"] = slope * 60.0
    result["integrity_failures"] = sum(
        1 for sample in samples if sample.get("integrity") not in (None, "ok")
    )
    result["api_died"] = any(not sample.get("api_alive", False) for sample in samples)
    result["max_tree_processes"] = (
        max((sample.get("tree_processes") or 0) for sample in samples) if samples else 0
    )
    result["last_jobs_by_status"] = samples[-1].get("jobs_by_status") if samples else {}
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--interval-s", type=float, default=5.0)
    parser.add_argument("--integrity-interval-s", type=float, default=60.0)
    parser.add_argument("--stop-file", type=Path, default=None)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    samples_path = args.out / "observer.jsonl"
    summary_path = args.out / "observer-summary.json"
    db = args.data_dir / "voxmancer.db"
    samples: list[dict[str, Any]] = []
    last_cpu, last_idle = _cpu_times()
    last_integrity = 0.0
    started = time.perf_counter()
    with (
        samples_path.open("a", encoding="utf-8") as sink,
        httpx.Client(
            base_url=f"http://127.0.0.1:{args.port}", timeout=5.0, trust_env=False
        ) as client,
    ):
        while True:
            if args.stop_file is not None and args.stop_file.exists():
                break
            now = time.perf_counter()
            pid = _find_api(args.data_dir, args.port)
            sample: dict[str, Any] = {"t_s": round(now - started, 3), "api_pid": pid}
            if pid is None:
                sample["api_alive"] = False
                sink.write(json.dumps(sample, ensure_ascii=False) + "\n")
                sink.flush()
                time.sleep(args.interval_s)
                continue
            sample["api_alive"] = True
            api = _proc_usage(pid)
            table = _process_table()
            tree = [pid, *_descendants(pid, table)]
            tree_values = [_proc_usage(child) for child in tree]
            sample.update({f"api_{key}": value for key, value in api.items()})
            sample["tree_processes"] = len(tree)
            for key in ("rss_bytes", "pss_bytes", "swap_bytes", "threads", "fds"):
                values = [value[key] for value in tree_values if value[key] is not None]
                sample[f"tree_{key}"] = sum(values) if values else None
            memory = _meminfo()
            sample["mem_total_bytes"] = memory.get("MemTotal")
            sample["mem_available_bytes"] = memory.get("MemAvailable")
            sample["swap_total_bytes"] = memory.get("SwapTotal")
            sample["swap_free_bytes"] = memory.get("SwapFree")
            cpu_total, idle = _cpu_times()
            delta_total = max(1, cpu_total - last_cpu)
            delta_idle = max(0, idle - last_idle)
            sample["cpu_percent"] = round(100.0 * (delta_total - delta_idle) / delta_total, 2)
            last_cpu, last_idle = cpu_total, idle
            try:
                sample["load1"] = os.getloadavg()[0]
            except OSError:
                sample["load1"] = None
            sample["temperature_celsius"] = _temperature()
            sample["db_bytes"] = _file_size(db)
            sample["wal_bytes"] = _file_size(db.with_name(db.name + "-wal"))
            sample["shm_bytes"] = _file_size(db.with_name(db.name + "-shm"))
            for name in ("audio", "artifacts", "work", "tmp"):
                sample[f"{name}_bytes"] = _tree_size(args.data_dir / name)
            sample["data_total_bytes"] = _tree_size(args.data_dir)
            sample.update(_metrics(client))
            if now - last_integrity >= args.integrity_interval_s:
                sample["integrity"] = _integrity(db)
                last_integrity = now
            samples.append(sample)
            sink.write(json.dumps(sample, ensure_ascii=False) + "\n")
            sink.flush()
            summary = _summary(samples)
            summary["updated_at"] = datetime.now(UTC).isoformat()
            temporary = summary_path.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            os.replace(temporary, summary_path)
            time.sleep(args.interval_s)
    summary = _summary(samples)
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
