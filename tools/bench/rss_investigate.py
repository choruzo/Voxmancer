#!/usr/bin/env python3
"""Load/rest experiment for the M4-R11 API RSS question.

The two-hour soak (M4-E09) left one failed check: API RSS grew from 94.37 to
119.18 MiB while DB, WAL, integrity and retention stayed bounded. This harness
does not re-run the soak. It isolates the question with alternating windows:

- **load**: keep a fixed number of jobs in flight (the same kind of churn);
- **rest**: submit nothing and wait until the queue and the engine are idle.

While it runs, two independent series are recorded:

1. the API's own opt-in probe (``VOXMANCER_MEMORY_PROBE_PATH``): RSS, PSS,
   ``Private_Dirty``, ``Anonymous``, ``VmData``, threads, file descriptors,
   ``tracemalloc`` current/peak and top allocations, GC counts and the sizes of
   the long-lived manager/token/lease structures;
2. this harness: ``/proc`` reads of the API and its descendants, classified into
   engine, ffmpeg/ffprobe and aggregate pipeline, plus ``/api/v1/system``.

The analysis separates three hypotheses instead of asserting one:

- Python objects retained (traced bytes grow and top frames name a line);
- allocator/page-cache reuse (RSS/``Private_Dirty`` grow while traced bytes stay
  flat, and the rest window gives memory back or plateaus);
- no reproduction (flat in both signals).

It never calls ``gc.collect()`` and never changes the soak threshold. The output
is evidence, not a retrospective verdict.

Usage::

    .venv/bin/python tools/bench/rss_investigate.py \\
      --audio /tmp/opencode/voxmancer-m4/natural-tech/clips/tech-nat-0001.wav \\
      --binary /tmp/opencode/voxmancer-m1/bin/crispasr-linux-x86_64/crispasr \\
      --model /home/ai/models/voxmancer/cohere-nano/cohere-transcribe-2-nano-q4_k.gguf \\
      --load-s 180 --rest-s 120 --cycles 3 --concurrency 2 \\
      --out benchmarks/m4/M4-E09 --run-id rss-loadrest-20261211
"""

from __future__ import annotations

import argparse
import asyncio
import json
import platform
import shutil
import statistics
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

BENCH_DIR = Path(__file__).resolve().parent
REPO_ROOT = BENCH_DIR.parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(BENCH_DIR))

import httpx  # noqa: E402
from concurrency import (  # noqa: E402
    RunConfig,
    ServerHandle,
    build_server_env,
    start_server,
    wait_healthy,
)
from m4 import gpu_fingerprint  # noqa: E402
from run import cpu_model, mem_total_gib  # noqa: E402

from voxmancer.audio.probe import probe, sha256_file  # noqa: E402

DEFAULT_OUT_ROOT = REPO_ROOT / "benchmarks" / "m4"
PHASES = ("load", "rest")


@dataclass
class Config:
    audio: Path
    binary: Path | None = None
    model: Path | None = None
    model_label: str = "nano"
    quant: str = "q4_k"
    threads: int = 4
    language: str = "es"
    concurrency: int = 2
    cycles: int = 3
    load_s: float = 180.0
    rest_s: float = 120.0
    interval_s: float = 2.0
    probe_interval_s: float = 10.0
    timeout_s: float = 300.0
    min_free_mib: float = 1024.0
    fake: bool = False
    fake_delay_s: float = 0.0
    port: int = 8099
    out: Path = field(default_factory=lambda: DEFAULT_OUT_ROOT / "M4-E09")
    run_id: str = ""
    force: bool = False
    notes: str = ""


@dataclass
class PhaseState:
    phase: str = "warmup"
    cycle: int = 0


# --------------------------------------------------------------------------- #
# /proc helpers (independent of the API probe)
# --------------------------------------------------------------------------- #


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _status(pid: int) -> dict[str, int]:
    text = _read_text(Path("/proc") / str(pid) / "status")
    if text is None:
        return {}
    values: dict[str, int] = {}
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        parts = rest.split()
        if not parts:
            continue
        try:
            raw = int(parts[0])
        except ValueError:
            continue
        values[name.strip()] = raw if name.strip() == "Threads" else raw * 1024
    return values


def _smaps(pid: int) -> dict[str, int]:
    text = _read_text(Path("/proc") / str(pid) / "smaps_rollup")
    if text is None:
        return {}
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
    return values


def _fd_count(pid: int) -> int | None:
    directory = Path("/proc") / str(pid) / "fd"
    try:
        return sum(1 for _ in directory.iterdir())
    except OSError:
        return None


def _children(pid: int) -> list[int]:
    """All descendants of ``pid`` by scanning ``/proc`` (no API knowledge)."""
    entries: list[tuple[int, int]] = []
    try:
        proc_entries = list(Path("/proc").iterdir())
    except OSError:
        return []
    for entry in proc_entries:
        if not entry.name.isdigit():
            continue
        text = _read_text(entry / "stat")
        if text is None:
            continue
        close = text.rfind(")")
        if close < 0:
            continue
        fields = text[close + 2 :].split()
        if len(fields) < 2:
            continue
        try:
            entries.append((int(entry.name), int(fields[1])))
        except ValueError:
            continue
    found: list[int] = []
    frontier = [pid]
    seen = {pid}
    while frontier:
        current = frontier.pop()
        for child, parent in entries:
            if parent == current and child not in seen:
                seen.add(child)
                found.append(child)
                frontier.append(child)
    return sorted(found)


def _comm(pid: int) -> str:
    text = _read_text(Path("/proc") / str(pid) / "comm")
    return (text or "").strip()


def classify_processes(pid: int) -> dict[str, Any]:
    """Split the API descendants into engine, ffmpeg/ffprobe and the rest."""
    engine_rss = 0
    ffmpeg_rss = 0
    other_rss = 0
    counts = {"engine": 0, "ffmpeg": 0, "ffprobe": 0, "other": 0}
    pids = _children(pid)
    if not pids:
        return {
            "processes": 0,
            "engine_rss_bytes": None,
            "ffmpeg_rss_bytes": None,
            "other_rss_bytes": None,
            "pipeline_rss_bytes": None,
            "counts": counts,
        }
    for child in pids:
        rss = _status(child).get("VmRSS")
        if rss is None:
            continue
        name = _comm(child).lower()
        if name in {"crispasr", "crispasr.exe"} or "crispasr" in name:
            engine_rss += rss
            counts["engine"] += 1
        elif name == "ffmpeg":
            ffmpeg_rss += rss
            counts["ffmpeg"] += 1
        elif name == "ffprobe":
            ffmpeg_rss += rss
            counts["ffprobe"] += 1
        else:
            other_rss += rss
            counts["other"] += 1
    return {
        "processes": len(pids),
        "engine_rss_bytes": engine_rss,
        "ffmpeg_rss_bytes": ffmpeg_rss,
        "other_rss_bytes": other_rss,
        "pipeline_rss_bytes": engine_rss + ffmpeg_rss + other_rss,
        "counts": counts,
    }


def external_sample(pid: int, phase: str, cycle: int, elapsed_s: float) -> dict[str, Any]:
    status = _status(pid)
    rollup = _smaps(pid)
    return {
        "wall_utc": datetime.now(UTC).isoformat(),
        "elapsed_s": round(elapsed_s, 3),
        "phase": phase,
        "cycle": cycle,
        "api": {
            "rss_bytes": status.get("VmRSS"),
            "vm_data_bytes": status.get("VmData"),
            "threads": status.get("Threads"),
            "fds": _fd_count(pid),
            "pss_bytes": rollup.get("Pss"),
            "private_dirty_bytes": rollup.get("Private_Dirty"),
            "anonymous_bytes": rollup.get("Anonymous"),
        },
        "tree": classify_processes(pid),
    }


# --------------------------------------------------------------------------- #
# Load driving
# --------------------------------------------------------------------------- #


def _record(job_id: str | None = None) -> dict[str, Any]:
    return {
        "job_id": job_id,
        "status": "submitted",
        "http_status": None,
        "submit_s": None,
        "wall_s": None,
        "error_code": None,
        "error_reason": None,
    }


async def _run_job(
    client: httpx.AsyncClient,
    *,
    audio: Path,
    audio_bytes: bytes,
    audio_seconds: float,
    language: str,
    timeout_s: float,
    record: dict[str, Any],
) -> None:
    started = time.perf_counter()
    try:
        response = await client.post(
            "/api/v1/jobs",
            files={"file": (audio.name, audio_bytes, "audio/wav")},
            data={"language": language, "word_timestamps": "true"},
        )
        record["http_status"] = response.status_code
        record["submit_s"] = round(time.perf_counter() - started, 4)
        if response.status_code != 202:
            record.update(
                status="failed",
                error_code=f"http_{response.status_code}",
                error_reason=response.text[:300],
            )
            return
        record["job_id"] = str(response.json()["id"])
        deadline = time.perf_counter() + timeout_s
        while time.perf_counter() < deadline:
            poll = await client.get(f"/api/v1/jobs/{record['job_id']}")
            poll.raise_for_status()
            payload = poll.json()
            if payload.get("status") == "completed":
                record["status"] = "completed"
                record["audio_seconds"] = payload.get("audio_duration_s") or audio_seconds
                return
            if payload.get("status") in {"failed", "cancelled"}:
                record.update(
                    status="failed",
                    error_code=payload.get("error_code") or payload.get("status"),
                    error_reason=payload.get("error_message"),
                )
                return
            await asyncio.sleep(0.2)
        record.update(status="failed", error_code="client_timeout")
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        record.update(status="failed", error_code=type(exc).__name__, error_reason=str(exc))
    finally:
        record["wall_s"] = round(time.perf_counter() - started, 4)


async def _system_state(client: httpx.AsyncClient) -> dict[str, Any]:
    try:
        response = await client.get("/api/v1/system")
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError):
        return {}
    resources = payload.get("resources") or {}
    disk = (resources.get("disk") or {}).get("data_dir_bytes") or {}
    return {
        "api_rss_bytes": resources.get("process_rss_bytes"),
        "api_inference_rss_bytes": resources.get("inference_rss_bytes"),
        "memory_available_bytes": (resources.get("memory") or {}).get("available_bytes"),
        "queue_depth": payload.get("queue_depth"),
        "db_bytes": disk.get("database"),
        "wal_bytes": disk.get("wal"),
    }


async def sample_loop(
    client: httpx.AsyncClient,
    pid: int,
    *,
    stop: asyncio.Event,
    state: PhaseState,
    samples: list[dict[str, Any]],
    sink: TextIO,
    interval_s: float,
    run_started: float,
) -> None:
    while not stop.is_set():
        elapsed = time.perf_counter() - run_started
        sample = external_sample(pid, state.phase, state.cycle, elapsed)
        sample.update(await _system_state(client))
        samples.append(sample)
        sink.write(json.dumps(sample, ensure_ascii=False) + "\n")
        sink.flush()
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval_s)
        except TimeoutError:
            pass


async def load_window(
    client: httpx.AsyncClient,
    cfg: Config,
    *,
    audio: Path,
    audio_bytes: bytes,
    audio_seconds: float,
    cycle: int,
    records: list[dict[str, Any]],
) -> None:
    active: set[asyncio.Task[None]] = set()
    deadline = time.perf_counter() + cfg.load_s
    try:
        while time.perf_counter() < deadline:
            while len(active) < cfg.concurrency and time.perf_counter() < deadline:
                record = _record()
                records.append(record)
                task = asyncio.create_task(
                    _run_job(
                        client,
                        audio=audio,
                        audio_bytes=audio_bytes,
                        audio_seconds=audio_seconds,
                        language=cfg.language,
                        timeout_s=cfg.timeout_s,
                        record=record,
                    )
                )
                active.add(task)
            if active:
                _done, pending = await asyncio.wait(
                    active,
                    timeout=min(1.0, max(0.0, deadline - time.perf_counter())),
                    return_when=asyncio.FIRST_COMPLETED,
                )
                active = set(pending)
            else:
                await asyncio.sleep(0.1)
                break
        if active:
            await asyncio.gather(*active, return_exceptions=True)
    finally:
        for task in active:
            task.cancel()
        if active:
            await asyncio.gather(*active, return_exceptions=True)


async def rest_window(
    client: httpx.AsyncClient,
    cfg: Config,
    *,
    cycle: int,
    records: list[dict[str, Any]],
) -> None:
    deadline = time.perf_counter() + cfg.rest_s
    # Wait until the queue and engine report idle, then hold the rest window.
    while time.perf_counter() < deadline:
        state = await _system_state(client)
        queue = state.get("queue_depth")
        engine = state.get("api_inference_rss_bytes")
        if (queue in (0, None)) and engine is None and time.perf_counter() < deadline:
            break
        await asyncio.sleep(0.5)
    remaining = deadline - time.perf_counter()
    if remaining > 0:
        await asyncio.sleep(remaining)


# --------------------------------------------------------------------------- #
# Analysis
# --------------------------------------------------------------------------- #


def _slope_per_minute(points: Sequence[tuple[float, float]]) -> float | None:
    if len(points) < 3:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return None
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=False))
    return (sxy / sxx) * 60.0


def _max_non_null(values: Sequence[Any]) -> Any:
    present = [value for value in values if value is not None]
    return max(present) if present else None


def _get_path(sample: dict[str, Any], path: str) -> Any:
    current: Any = sample
    for part in path.split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def _sample_time(sample: dict[str, Any], base: float | None) -> float | None:
    if sample.get("elapsed_s") is not None:
        return float(sample["elapsed_s"])
    stamp = sample.get("wall_utc")
    if stamp is None:
        return None
    try:
        seconds = datetime.fromisoformat(str(stamp)).timestamp()
    except ValueError:
        return None
    return seconds if base is None else seconds - base


def _series_stats(
    samples: Sequence[dict[str, Any]], key: str, *, phase: str | None = None
) -> dict[str, Any]:
    points: list[tuple[float, float]] = []
    values: list[float] = []
    base: float | None = None
    for sample in samples:
        if sample.get("wall_utc") is not None and sample.get("elapsed_s") is None:
            try:
                base = datetime.fromisoformat(str(sample["wall_utc"])).timestamp()
            except ValueError:
                base = None
            break
    for sample in samples:
        if phase is not None and sample.get("phase") != phase:
            continue
        value = _get_path(sample, key)
        if not isinstance(value, int | float):
            continue
        when = _sample_time(sample, base)
        if when is None:
            continue
        points.append((when, float(value)))
        values.append(float(value))
    if not values:
        return {
            "n": 0,
            "first": None,
            "last": None,
            "min": None,
            "max": None,
            "slope_per_min": None,
        }
    return {
        "n": len(values),
        "first": values[0],
        "last": values[-1],
        "delta": values[-1] - values[0],
        "min": min(values),
        "max": max(values),
        "median": statistics.median(values),
        "slope_per_min": _slope_per_minute(points),
    }


def _probe_near(probe: Sequence[dict[str, Any]], wall_utc: str) -> dict[str, Any] | None:
    if not probe:
        return None
    target = datetime.fromisoformat(wall_utc).timestamp()
    best: dict[str, Any] | None = None
    best_distance = float("inf")
    for sample in probe:
        try:
            stamp = datetime.fromisoformat(str(sample["wall_utc"])).timestamp()
        except (KeyError, ValueError):
            continue
        distance = abs(stamp - target)
        if distance < best_distance:
            best = sample
            best_distance = distance
    return best


def _frame_map(sample: dict[str, Any] | None) -> dict[str, int]:
    output: dict[str, int] = {}
    if not sample:
        return output
    for item in sample.get("tracemalloc_top") or []:
        frames = item.get("frames") or []
        if not frames:
            continue
        here = frames[0]
        key = f"{here.get('file')}:{here.get('line')}"
        output[key] = output.get(key, 0) + int(item.get("size_bytes") or 0)
    return output


def analyze(
    samples: Sequence[dict[str, Any]], probe_samples: Sequence[dict[str, Any]], cfg: Config
) -> dict[str, Any]:
    cycles: list[dict[str, Any]] = []
    for cycle in range(1, cfg.cycles + 1):
        load = [s for s in samples if s["phase"] == "load" and s["cycle"] == cycle]
        rest = [s for s in samples if s["phase"] == "rest" and s["cycle"] == cycle]
        if not load or not rest:
            continue
        load_end = load[-1]
        rest_end = rest[-1]
        probe_load_end = _probe_near(probe_samples, load_end["wall_utc"])
        probe_rest_end = _probe_near(probe_samples, rest_end["wall_utc"])
        cycles.append(
            {
                "cycle": cycle,
                "load_samples": len(load),
                "rest_samples": len(rest),
                "load_start_api_rss": load[0]["api"]["rss_bytes"],
                "load_end_api_rss": load_end["api"]["rss_bytes"],
                "rest_end_api_rss": rest_end["api"]["rss_bytes"],
                "load_start_private_dirty": load[0]["api"]["private_dirty_bytes"],
                "load_end_private_dirty": load_end["api"]["private_dirty_bytes"],
                "rest_end_private_dirty": rest_end["api"]["private_dirty_bytes"],
                "load_start_pss": load[0]["api"]["pss_bytes"],
                "load_end_pss": load_end["api"]["pss_bytes"],
                "rest_end_pss": rest_end["api"]["pss_bytes"],
                "load_max_pipeline_rss": _max_non_null(
                    [s["tree"]["pipeline_rss_bytes"] for s in load]
                ),
                "load_max_engine_rss": _max_non_null([s["tree"]["engine_rss_bytes"] for s in load]),
                "load_max_ffmpeg_rss": _max_non_null([s["tree"]["ffmpeg_rss_bytes"] for s in load]),
                "tracemalloc_load_end": None
                if probe_load_end is None
                else probe_load_end.get("tracemalloc_current_bytes"),
                "tracemalloc_rest_end": None
                if probe_rest_end is None
                else probe_rest_end.get("tracemalloc_current_bytes"),
                "probe_rest_end": probe_rest_end,
            }
        )

    probe_by_cycle: dict[int, dict[str, Any]] = {
        cycle["cycle"]: {"rest_end": cycle.pop("probe_rest_end")} for cycle in cycles
    }

    first_rest_rss = cycles[0]["rest_end_api_rss"] if cycles else None
    last_rest_rss = cycles[-1]["rest_end_api_rss"] if cycles else None
    first_rest_trace = cycles[0]["tracemalloc_rest_end"] if cycles else None
    last_rest_trace = cycles[-1]["tracemalloc_rest_end"] if cycles else None
    first_rest_private = cycles[0]["rest_end_private_dirty"] if cycles else None
    last_rest_private = cycles[-1]["rest_end_private_dirty"] if cycles else None

    rest_deltas = [
        cycle["rest_end_api_rss"] - cycle["load_end_api_rss"]
        for cycle in cycles
        if cycle["rest_end_api_rss"] is not None and cycle["load_end_api_rss"] is not None
    ]
    traced_growth = (
        None
        if first_rest_trace is None or last_rest_trace is None
        else last_rest_trace - first_rest_trace
    )
    rss_growth = (
        None if first_rest_rss is None or last_rest_rss is None else last_rest_rss - first_rest_rss
    )
    private_growth = (
        None
        if first_rest_private is None or last_rest_private is None
        else last_rest_private - first_rest_private
    )
    last_rest_slope = _slope_per_minute(
        [
            (float(s["elapsed_s"]), float(s["api"]["rss_bytes"]))
            for s in samples
            if s["phase"] == "rest"
            and s["cycle"] == (cycles[-1]["cycle"] if cycles else 0)
            and s["api"]["rss_bytes"] is not None
        ]
    )

    first_cycle_growth = None
    if cycles:
        first = cycles[0]
        if first["load_start_api_rss"] is not None and first["rest_end_api_rss"] is not None:
            first_cycle_growth = first["rest_end_api_rss"] - first["load_start_api_rss"]
    if not cycles:
        verdict = "insufficient_data"
        reason = "no complete load/rest cycle was recorded"
    elif traced_growth is not None and traced_growth > 1024 * 1024:
        verdict = "python_heap_growth"
        reason = "tracemalloc current grew by more than 1 MiB between rest windows"
    elif (
        rss_growth is not None
        and rss_growth <= 2 * 1024 * 1024
        and first_cycle_growth is not None
        and first_cycle_growth > 5 * 1024 * 1024
    ):
        verdict = "one_time_plateau"
        reason = (
            "RSS made a one-time step during the first load window and the later rest "
            "windows stayed flat or gave memory back; traced Python allocations did not grow"
        )
    elif rss_growth is not None and rss_growth <= 2 * 1024 * 1024:
        verdict = "reusable_plateau"
        reason = "rest windows stayed flat; growth is not monotonic across cycles"
    elif (
        rss_growth is not None
        and rss_growth > 2 * 1024 * 1024
        and (traced_growth is None or traced_growth <= 1024 * 1024)
    ):
        verdict = "non_python_growth"
        reason = "RSS/Private_Dirty grew while traced Python allocations stayed flat"
    else:
        verdict = "unresolved"
        reason = "signals disagree; see per-cycle and frame deltas"

    attribution: list[dict[str, Any]] = []
    if len(cycles) >= 2:
        first_map = _frame_map(probe_by_cycle.get(cycles[0]["cycle"], {}).get("rest_end"))
        last_map = _frame_map(probe_by_cycle.get(cycles[-1]["cycle"], {}).get("rest_end"))
        for key in sorted(set(first_map) | set(last_map)):
            delta = last_map.get(key, 0) - first_map.get(key, 0)
            if delta:
                attribution.append(
                    {
                        "frame": key,
                        "first_bytes": first_map.get(key, 0),
                        "last_bytes": last_map.get(key, 0),
                        "delta_bytes": delta,
                    }
                )
        attribution.sort(key=lambda item: abs(item["delta_bytes"]), reverse=True)

    return {
        "verdict": verdict,
        "reason": reason,
        "cycles": cycles,
        "summary": {
            "rss_first_rest": first_rest_rss,
            "rss_last_rest": last_rest_rss,
            "rss_growth_bytes": rss_growth,
            "first_cycle_growth_bytes": first_cycle_growth,
            "tracemalloc_first_rest": first_rest_trace,
            "tracemalloc_last_rest": last_rest_trace,
            "tracemalloc_growth_bytes": traced_growth,
            "private_dirty_growth_bytes": private_growth,
            "rest_rss_deltas": rest_deltas,
            "last_rest_rss_slope_bytes_per_min": last_rest_slope,
        },
        "tracemalloc_attribution": attribution[:20],
        "probe_series": {
            "rss": _series_stats(probe_samples, "rss_bytes"),
            "private_dirty": _series_stats(probe_samples, "private_dirty_bytes"),
            "tracemalloc": _series_stats(probe_samples, "tracemalloc_current_bytes"),
            "gc_tracked": _series_stats(probe_samples, "gc_tracked_objects"),
            "threads": _series_stats(probe_samples, "threads"),
            "fds": _series_stats(probe_samples, "fds"),
            "sqlite_fds": _series_stats(probe_samples, "sqlite_fds"),
            "asyncio_tasks": _series_stats(probe_samples, "asyncio_tasks"),
        },
        "external_series": {
            "api_rss": _series_stats(samples, "api.rss_bytes"),
            "api_pss": _series_stats(samples, "api.pss_bytes"),
            "private_dirty": _series_stats(samples, "api.private_dirty_bytes"),
            "pipeline_rss": _series_stats(samples, "tree.pipeline_rss_bytes"),
            "engine_rss": _series_stats(samples, "tree.engine_rss_bytes"),
            "ffmpeg_rss": _series_stats(samples, "tree.ffmpeg_rss_bytes"),
        },
    }


# --------------------------------------------------------------------------- #
# Run
# --------------------------------------------------------------------------- #


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def _server_env(cfg: Config, data_dir: Path, probe_path: Path) -> dict[str, str]:
    environment = build_server_env(
        data_dir=data_dir,
        host="127.0.0.1",
        port=cfg.port,
        level_max=cfg.concurrency,
        fake=cfg.fake,
        fake_delay_s=cfg.fake_delay_s,
        binary=cfg.binary,
        model=cfg.model,
        threads=cfg.threads,
        timeout_s=cfg.timeout_s,
    )
    environment.update(
        {
            "VOXMANCER_RETENTION_AUDIO_S": "60",
            "VOXMANCER_RETENTION_ARTIFACT_S": "60",
            "VOXMANCER_RETENTION_SWEEP_S": "30",
            "VOXMANCER_MEMORY_PROBE_PATH": str(probe_path),
            "VOXMANCER_MEMORY_PROBE_INTERVAL_S": str(cfg.probe_interval_s),
        }
    )
    return environment


def build_fingerprint(
    cfg: Config, *, audio_sha: str, audio_duration: float, pid: int
) -> dict[str, Any]:
    return {
        "run_id": cfg.run_id,
        "created_at": datetime.now(UTC).isoformat(),
        "experiment_id": "M4-E09",
        "hypothesis": "M4-R11",
        "scenario": "rss-load-rest",
        "fake": cfg.fake,
        "host": {
            "cpu": cpu_model(),
            "ram_gib": mem_total_gib(),
            "kernel": platform.release(),
            "python": platform.python_version(),
        },
        "api_pid": pid,
        "audio": {"name": cfg.audio.name, "sha256": audio_sha, "duration_s": audio_duration},
        "variables": {
            "concurrency": cfg.concurrency,
            "cycles": cfg.cycles,
            "load_s": cfg.load_s,
            "rest_s": cfg.rest_s,
            "threads": cfg.threads,
            "model": cfg.model_label,
            "quant": cfg.quant,
        },
        "gpu": gpu_fingerprint(),
    }


async def execute(
    cfg: Config, run_dir: Path, handle: ServerHandle, audio_bytes: bytes, audio_seconds: float
) -> dict[str, Any]:
    base_url = f"http://127.0.0.1:{cfg.port}"
    samples: list[dict[str, Any]] = []
    records: list[dict[str, Any]] = []
    stop = asyncio.Event()
    state = PhaseState()
    run_started = time.perf_counter()
    async with httpx.AsyncClient(base_url=base_url, timeout=60.0, trust_env=False) as client:
        sampler = asyncio.create_task(
            sample_loop(
                client,
                handle.proc.pid,
                stop=stop,
                state=state,
                samples=samples,
                sink=(run_dir / "samples.jsonl").open("w", encoding="utf-8"),
                interval_s=cfg.interval_s,
                run_started=run_started,
            )
        )
        try:
            # Warm-up: one job to load the model, not counted as a cycle.
            warm = _record()
            await _run_job(
                client,
                audio=cfg.audio,
                audio_bytes=audio_bytes,
                audio_seconds=audio_seconds,
                language=cfg.language,
                timeout_s=cfg.timeout_s,
                record=warm,
            )
            records.append(warm)
            for cycle in range(1, cfg.cycles + 1):
                state.phase = "load"
                state.cycle = cycle
                await load_window(
                    client,
                    cfg,
                    audio=cfg.audio,
                    audio_bytes=audio_bytes,
                    audio_seconds=audio_seconds,
                    cycle=cycle,
                    records=records,
                )
                state.phase = "rest"
                await rest_window(client, cfg, cycle=cycle, records=records)
        finally:
            stop.set()
            await asyncio.gather(sampler, return_exceptions=True)

    probe_samples = _load_jsonl(run_dir / "probe.jsonl")
    analysis = analyze(samples, probe_samples, cfg)
    counts = {
        "completed": sum(1 for row in records if row.get("status") == "completed"),
        "failed": sum(1 for row in records if row.get("status") == "failed"),
        "submitted": len(records),
    }
    return {
        "run_id": cfg.run_id,
        "analysis": analysis,
        "jobs": counts,
        "duration_s": round(time.perf_counter() - run_started, 3),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M4-R11 RSS load/rest investigation")
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--binary", type=Path, default=None)
    parser.add_argument("--model", type=Path, default=None)
    parser.add_argument("--model-label", default="nano")
    parser.add_argument("--quant", default="q4_k")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--language", default="es")
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--cycles", type=int, default=3)
    parser.add_argument("--load-s", type=float, default=180.0)
    parser.add_argument("--rest-s", type=float, default=120.0)
    parser.add_argument("--interval-s", type=float, default=2.0)
    parser.add_argument("--probe-interval-s", type=float, default=10.0)
    parser.add_argument("--timeout-s", type=float, default=300.0)
    parser.add_argument("--min-free-mib", type=float, default=1024.0)
    parser.add_argument("--fake", action="store_true")
    parser.add_argument("--fake-delay-s", type=float, default=0.0)
    parser.add_argument("--port", type=int, default=8099)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_ROOT / "M4-E09")
    parser.add_argument("--run-id", default="")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--notes", default="")
    args = parser.parse_args(argv)

    if not args.fake and (args.binary is None or args.model is None):
        parser.error("--binary and --model are required unless --fake is used")
    if args.concurrency <= 0 or args.cycles <= 0:
        parser.error("--concurrency and --cycles must be positive")
    if args.load_s <= 0 or args.rest_s <= 0:
        parser.error("--load-s and --rest-s must be positive")

    cfg = Config(
        audio=args.audio,
        binary=args.binary,
        model=args.model,
        model_label=args.model_label,
        quant=args.quant,
        threads=args.threads,
        language=args.language,
        concurrency=args.concurrency,
        cycles=args.cycles,
        load_s=args.load_s,
        rest_s=args.rest_s,
        interval_s=args.interval_s,
        probe_interval_s=args.probe_interval_s,
        timeout_s=args.timeout_s,
        min_free_mib=args.min_free_mib,
        fake=args.fake,
        fake_delay_s=args.fake_delay_s,
        port=args.port,
        out=args.out,
        run_id=args.run_id or "rss-loadrest-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"),
        force=args.force,
        notes=args.notes,
    )
    run_dir = cfg.out / cfg.run_id
    if run_dir.exists() and any(run_dir.iterdir()) and not cfg.force:
        print(f"run directory is not empty: {run_dir} (use --force)", file=sys.stderr)
        return 2
    run_dir.mkdir(parents=True, exist_ok=True)

    audio = cfg.audio.resolve()
    if not audio.is_file():
        print(f"audio not found: {audio}", file=sys.stderr)
        return 2
    info = probe(audio)
    audio_sha = sha256_file(audio)
    audio_bytes = audio.read_bytes()
    print(
        f"[setup] audio {audio.name} {info.duration_s:.3f}s sha256={audio_sha[:12]}",
        file=sys.stderr,
    )

    data_dir = run_dir / "data"
    if data_dir.exists():
        shutil.rmtree(data_dir)
    data_dir.mkdir(parents=True)
    # The API writes its probe to this path; keep it outside the data dir so
    # retention cleanup cannot touch it.
    probe_path = run_dir / "probe.jsonl"
    if probe_path.exists():
        probe_path.unlink()
    environment = _server_env(cfg, data_dir, probe_path)

    server_cfg = RunConfig(
        audio=audio,
        levels=[cfg.concurrency],
        binary=cfg.binary,
        model=cfg.model,
        model_label=cfg.model_label,
        quant=cfg.quant,
        threads=cfg.threads,
        language=cfg.language,
        fake=cfg.fake,
        fake_delay_s=cfg.fake_delay_s,
        port=cfg.port,
        out=cfg.out,
        run_id=cfg.run_id,
    )
    handle = start_server(server_cfg, data_dir, environment)
    try:
        if not wait_healthy(handle, cfg.port, 60.0):
            print("[error] server did not become healthy", file=sys.stderr)
            print(handle.log_tail(), file=sys.stderr)
            return 2
        _write_json(
            run_dir / "fingerprint.json",
            build_fingerprint(
                cfg, audio_sha=audio_sha, audio_duration=info.duration_s, pid=handle.proc.pid
            ),
        )
        _write_json(
            run_dir / "manifest.json",
            {
                "experiment_id": "M4-E09",
                "run_id": cfg.run_id,
                "scenario": "rss-load-rest",
                "hypothesis": "M4-R11",
                "audio": {"name": audio.name, "sha256": audio_sha, "duration_s": info.duration_s},
                "variables": {
                    "concurrency": cfg.concurrency,
                    "cycles": cfg.cycles,
                    "load_s": cfg.load_s,
                    "rest_s": cfg.rest_s,
                    "probe_interval_s": cfg.probe_interval_s,
                },
                "notes": cfg.notes,
            },
        )
        result = asyncio.run(execute(cfg, run_dir, handle, audio_bytes, info.duration_s))
    finally:
        handle.stop(30.0)

    probe_samples = _load_jsonl(probe_path)
    samples = _load_jsonl(run_dir / "samples.jsonl")
    analysis = analyze(samples, probe_samples, cfg)
    summary = {
        "experiment_id": "M4-E09",
        "run_id": cfg.run_id,
        "scenario": "rss-load-rest",
        "generated_at": datetime.now(UTC).isoformat(),
        "fake": cfg.fake,
        "jobs": result["jobs"],
        "duration_s": result["duration_s"],
        "analysis": analysis,
        "limitations": [
            "The API probe is enabled for this run; it adds tracemalloc/gc sampling overhead.",
            "RSS is sampled discretely; short spikes between samples are not measured.",
            "This experiment does not re-run the two-hour soak and does not change its verdict.",
        ],
        "notes": cfg.notes,
    }
    _write_json(run_dir / "summary.json", summary)
    print(
        json.dumps(
            {
                "verdict": analysis["verdict"],
                "reason": analysis["reason"],
                "summary": analysis["summary"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
