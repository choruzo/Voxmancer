#!/usr/bin/env python3
"""Controlled M4.8 soak harness (protocol v0.2, experiment M4-E09).

Starts a disposable Voxmancer API server in a temporary data directory and keeps
a small, bounded number of jobs in flight for a fixed wall-clock window while
sampling the service, the inference processes, the data directory and the
retention sweeper. It is designed to be reproducible and to *not* fabricate
stability:

- Signals are recorded, never smoothed: RSS/DB/WAL drift is reported as a
  least-squares slope (units per minute) plus first/last/min/max. A ``stable``
  verdict only exists when explicit thresholds hold; a short run is labelled
  preliminary and is never presented as the protocol's 2 h evidence.
- Cancellation is scheduled deterministically (every Nth submitted job) and the
  terminal status is recorded. A cancelled job is not a failed job.
- Failures are first-class records with a stable ``error_code``; the run
  continues after a failed or cancelled job.
- Sampling and health probes run as separate tasks, so API responsiveness under
  inference is measured even while jobs are running.
- The server is stopped before the data directory is inspected, then the temp
  directory is removed. Residual ``crispasr`` processes are looked up by the
  unique temp-data-dir marker (the path the CLI is given); only processes that
  provably belong to this run are ever terminated.

Artifacts under ``<out>/<run_id>/``: ``manifest.json`` and ``fingerprint.json``
are written before the load; ``results.jsonl`` (one line per job) and
``samples.jsonl`` (one line per sample) while it runs; ``summary.json`` after.

``--fake`` runs the deterministic fake engine and labels every artifact
``"fake": true``. Those numbers are smoke data, never benchmark evidence.

Exit codes: ``0`` when the run finished (recorded failures included), ``2`` for
setup errors (missing audio/binary/model, unhealthy server, non-empty run dir).

Usage::

    python tools/bench/soak.py \\
      --binary /path/crispasr --model /path/nano-q4_k.gguf \\
      --model-label nano --quant q4_k --audio /path/spanish.wav \\
      --duration-s 600 --concurrency 2 --interval-s 5 \\
      --cancel-every 4 --retention-audio-s 60 --retention-artifact-s 60 \\
      --out benchmarks/m4/M4-E09 --run-id soak-20261210T120000Z
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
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
    SetupError,
    build_server_env,
    parse_prometheus_samples,
    safety_verdict,
    start_server,
    sum_metric,
    sum_metric_by_label,
    wait_healthy,
)
from m4 import gpu_fingerprint  # noqa: E402
from run import cpu_model, mem_total_gib, percentile  # noqa: E402

from voxmancer.audio.probe import probe, sha256_file  # noqa: E402
from voxmancer.engines.crispasr import CrispAsrEngine  # noqa: E402

TERMINAL_JOB_STATUSES = {"completed", "failed", "cancelled"}
DEFAULT_OUT_ROOT = REPO_ROOT / "benchmarks" / "m4"
DATA_DIR_KINDS = ("audio", "artifacts", "work", "database", "wal", "total")
API_RSS_GROWTH_RATIO = 0.10
DB_WAL_GROWTH_LIMIT_BYTES = 5 * 1024 * 1024
# M4-R03 revised criterion (declared before the 2 h soak). The old 5 MiB cap on
# DB+WAL conflated legitimate row growth with WAL churn. The revised rule looks
# at the two files separately and normalises by completed jobs:
#   - database growth per completed job is bounded (schema rows: jobs, events,
#     segments, artifacts), and
#   - WAL must be small after a checkpoint, because WAL growth is recoverable
#     and checkpointed on shutdown.
# A WAL that stays large *after* a successful TRUNCATE checkpoint is the real
# anomaly. The legacy cap is kept as an informational check so the original
# ten-minute stable=False result stays reproducible and is not rewritten.
DB_GROWTH_PER_JOB_LIMIT_BYTES = 16 * 1024
WAL_AFTER_CHECKPOINT_LIMIT_BYTES = 4 * 1024 * 1024
PROTOCOL_DEFAULT_DURATION_S = 2 * 3600
DEFAULT_MIN_FREE_MIB = 1024.0

# Keys kept as a flat resource series in samples.jsonl and summary.json.
RESOURCE_KEYS = (
    "api_rss_bytes",
    "inference_rss_bytes",
    "inference_pss_bytes",
    "inference_processes",
    "memory_available_bytes",
    "temperature_celsius_max",
    "cpu_utilization",
    "queue_depth",
    "inference_in_flight",
    "db_wal_bytes",
    "db_bytes",
    "wal_bytes",
    "data_dir_total_bytes",
)
SLOPE_KEYS = (
    "api_rss_bytes",
    "inference_rss_bytes",
    "db_wal_bytes",
    "db_bytes",
    "wal_bytes",
    "data_dir_total_bytes",
)


@dataclass
class SoakConfig:
    audio: Path
    audios: list[Path] = field(default_factory=list)
    duration_s: float = 600.0
    concurrency: int = 2
    interval_s: float = 5.0
    cancel_every: int = 4
    cancel_delay_s: float = 1.0
    retention_audio_s: int = 60
    retention_artifact_s: int = 60
    retention_sweep_s: int = 10
    out: Path = DEFAULT_OUT_ROOT / "M4-E09"
    run_id: str = ""
    binary: Path | None = None
    model: Path | None = None
    model_label: str = "nano"
    quant: str = "q4_k"
    language: str = "es"
    threads: int = 4
    experiment_id: str = "M4-E09"
    hypothesis: str = "H8"
    fake: bool = False
    fake_delay_s: float = 0.0
    port: int = 8098
    timeout_s: float = 3600.0
    engine_timeout_s: float = 3600.0
    min_free_mib: float = DEFAULT_MIN_FREE_MIB
    poll_interval_s: float = 0.2
    sample_interval_s: float = 2.0
    health_interval_s: float = 1.0
    drain_timeout_s: float = 60.0
    startup_timeout_s: float = 60.0
    shutdown_timeout_s: float = 30.0
    force: bool = False
    keep_data_dir: bool = False
    notes: str = ""


@dataclass(frozen=True)
class StabilityThresholds:
    """Explicit, documented bounds for the ``stable`` verdict."""

    api_rss_growth_ratio: float = API_RSS_GROWTH_RATIO
    db_wal_growth_bytes: int = DB_WAL_GROWTH_LIMIT_BYTES
    db_growth_per_job_bytes: int = DB_GROWTH_PER_JOB_LIMIT_BYTES
    wal_after_checkpoint_bytes: int = WAL_AFTER_CHECKPOINT_LIMIT_BYTES


@dataclass
class LoadState:
    """Shared state for the load loop and its background samplers."""

    t0: float
    stop: asyncio.Event = field(default_factory=asyncio.Event)
    abort_reason: str | None = None
    finalizing: bool = False


# --------------------------------------------------------------------------- #
# Pure helpers
# --------------------------------------------------------------------------- #


def least_squares_slope(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    """Ordinary least-squares slope ``dy/dx``; ``None`` if undefined."""
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    count = float(len(xs))
    mean_x = sum(xs) / count
    mean_y = sum(ys) / count
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if sxx == 0:
        return None
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=False))
    return sxy / sxx


def trend_per_minute(samples: Sequence[dict[str, Any]], key: str) -> float | None:
    """Least-squares slope of ``key`` over ``t_s`` seconds, expressed per minute."""
    xs: list[float] = []
    ys: list[float] = []
    for sample in samples:
        x = sample.get("t_s")
        y = sample.get(key)
        if x is None or y is None:
            continue
        xs.append(float(x))
        ys.append(float(y))
    slope = least_squares_slope(xs, ys)
    return None if slope is None else slope * 60.0


def series_stats(values: Sequence[float | int | None]) -> dict[str, Any]:
    """First/last/min/max of a series, ignoring missing points."""
    present = [float(value) for value in values if value is not None]
    if not present:
        return {"n": 0, "first": None, "last": None, "min": None, "max": None}
    return {
        "n": len(present),
        "first": present[0],
        "last": present[-1],
        "min": min(present),
        "max": max(present),
    }


def aggregate_resources(samples: Sequence[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per-resource bounds for every flat key in ``RESOURCE_KEYS``."""
    return {key: series_stats([sample.get(key) for sample in samples]) for key in RESOURCE_KEYS}


def aggregate_slopes(samples: Sequence[dict[str, Any]]) -> dict[str, float | None]:
    """Least-squares slope per minute for the drift-sensitive resources."""
    out: dict[str, float | None] = {}
    for key in SLOPE_KEYS:
        slope = trend_per_minute(samples, key)
        out[key] = None if slope is None else round(slope, 3)
    return out


def should_cancel(ordinal: int, cancel_every: int) -> bool:
    """True when the 1-based ``ordinal`` submission is an Nth job to cancel."""
    return cancel_every > 0 and ordinal > 0 and ordinal % cancel_every == 0


def cancellation_schedule(total: int, cancel_every: int) -> list[int]:
    """The 1-based submission ordinals the harness will ask to cancel."""
    return [ordinal for ordinal in range(1, total + 1) if should_cancel(ordinal, cancel_every)]


def stability_verdict(
    *,
    api_rss_first: int | float | None,
    api_rss_last: int | float | None,
    db_wal_first: int | float | None,
    db_wal_last: int | float | None,
    wal_peak_churn_bytes: int | float | None = None,
    db_first: int | float | None = None,
    db_last: int | float | None = None,
    wal_first: int | float | None = None,
    wal_last: int | float | None = None,
    completed_jobs: int = 0,
    wal_after_checkpoint_bytes: int | float | None = None,
    integrity_ok: bool | None = None,
    retention_ok: bool | None = None,
    residual_processes: int = 0,
    stale_leftover_files: int = 0,
    pending_sweep_files: int = 0,
    within_ttl_files: int = 0,
    within_ttl_bytes: int = 0,
    failed_jobs: int = 0,
    health_p95_ms: float | None = None,
    abort_reason: str | None = None,
    thresholds: StabilityThresholds | None = None,
) -> dict[str, Any]:
    """Evaluate the explicit stability thresholds; never infer a missing value."""
    limits = thresholds or StabilityThresholds()
    checks: list[dict[str, Any]] = []

    if api_rss_first is None or api_rss_last is None or api_rss_first <= 0:
        checks.append(
            {
                "name": "api_rss_growth",
                "passed": False,
                "evaluated": False,
                "detail": "insufficient API RSS samples; stability is not demonstrated",
            }
        )
    else:
        growth = float(api_rss_last) - float(api_rss_first)
        limit = float(api_rss_first) * limits.api_rss_growth_ratio
        checks.append(
            {
                "name": "api_rss_growth",
                "passed": growth <= limit,
                "evaluated": True,
                "growth_bytes": round(growth, 1),
                "limit_bytes": round(limit, 1),
                "growth_ratio": round(growth / float(api_rss_first), 4),
                "detail": (
                    f"API RSS grew {growth:.0f} B from {float(api_rss_first):.0f} B; "
                    f"limit is {limits.api_rss_growth_ratio:.0%} of the first value"
                ),
            }
        )

    if db_wal_first is None or db_wal_last is None:
        legacy = {
            "name": "db_wal_growth_legacy",
            "passed": False,
            "evaluated": False,
            "required": False,
            "detail": "insufficient DB+WAL samples",
        }
    else:
        growth = float(db_wal_last) - float(db_wal_first)
        legacy = {
            "name": "db_wal_growth_legacy",
            "passed": growth <= limits.db_wal_growth_bytes,
            "evaluated": True,
            "required": False,
            "growth_bytes": round(growth, 1),
            "limit_bytes": limits.db_wal_growth_bytes,
            "wal_peak_churn_bytes": None
            if wal_peak_churn_bytes is None
            else round(float(wal_peak_churn_bytes), 1),
            "detail": (
                f"Legacy informational cap: DB+WAL grew {growth:.0f} B; "
                f"cap {limits.db_wal_growth_bytes} B. Not part of the revised verdict."
            ),
        }
    checks.append(legacy)

    if db_first is None or db_last is None or completed_jobs <= 0:
        checks.append(
            {
                "name": "db_growth_per_job",
                "passed": False,
                "evaluated": False,
                "required": True,
                "detail": (
                    "insufficient database samples or no completed jobs; "
                    "per-job growth is not demonstrated"
                ),
            }
        )
    else:
        db_growth = float(db_last) - float(db_first)
        per_job = db_growth / float(completed_jobs)
        checks.append(
            {
                "name": "db_growth_per_job",
                "passed": per_job <= float(limits.db_growth_per_job_bytes),
                "evaluated": True,
                "required": True,
                "db_first_bytes": round(float(db_first), 1),
                "db_last_bytes": round(float(db_last), 1),
                "db_growth_bytes": round(db_growth, 1),
                "completed_jobs": completed_jobs,
                "growth_per_job_bytes": round(per_job, 1),
                "limit_bytes_per_job": limits.db_growth_per_job_bytes,
                "detail": (
                    f"database grew {db_growth:.0f} B over {completed_jobs} completed "
                    f"job(s) = {per_job:.0f} B/job; limit "
                    f"{limits.db_growth_per_job_bytes} B/job"
                ),
            }
        )

    if wal_after_checkpoint_bytes is None:
        checks.append(
            {
                "name": "wal_after_checkpoint",
                "passed": False,
                "evaluated": False,
                "required": True,
                "detail": ("no post-checkpoint WAL measurement; WAL recovery is not demonstrated"),
            }
        )
    else:
        checks.append(
            {
                "name": "wal_after_checkpoint",
                "passed": float(wal_after_checkpoint_bytes)
                <= float(limits.wal_after_checkpoint_bytes),
                "evaluated": True,
                "required": True,
                "wal_after_checkpoint_bytes": round(float(wal_after_checkpoint_bytes), 1),
                "limit_bytes": limits.wal_after_checkpoint_bytes,
                "detail": (
                    f"WAL is {float(wal_after_checkpoint_bytes):.0f} B after TRUNCATE "
                    f"checkpoint; limit {limits.wal_after_checkpoint_bytes} B"
                ),
            }
        )

    if wal_first is not None and wal_last is not None:
        checks.append(
            {
                "name": "wal_growth_informational",
                "passed": True,
                "evaluated": True,
                "required": False,
                "wal_first_bytes": round(float(wal_first), 1),
                "wal_last_bytes": round(float(wal_last), 1),
                "wal_growth_bytes": round(float(wal_last) - float(wal_first), 1),
                "detail": "WAL growth is recoverable via checkpoint; reported, not failed",
            }
        )

    if integrity_ok is not None:
        checks.append(
            {
                "name": "database_integrity",
                "passed": bool(integrity_ok),
                "evaluated": True,
                "required": True,
                "integrity_ok": bool(integrity_ok),
                "detail": "PRAGMA integrity_check" + (" passed" if integrity_ok else " failed"),
            }
        )

    if retention_ok is not None:
        checks.append(
            {
                "name": "retention_policy",
                "passed": bool(retention_ok),
                "evaluated": True,
                "required": True,
                "retention_ok": bool(retention_ok),
                "detail": "retention files within policy"
                if retention_ok
                else "retention policy violated",
            }
        )

    checks.append(
        {
            "name": "residual_processes",
            "passed": residual_processes == 0,
            "evaluated": True,
            "count": residual_processes,
            "detail": f"{residual_processes} residual crispasr process(es) after shutdown",
        }
    )
    checks.append(
        {
            "name": "leftover_files",
            "passed": stale_leftover_files == 0,
            "evaluated": True,
            "stale_files": stale_leftover_files,
            "pending_sweep_files": pending_sweep_files,
            "within_ttl_files": within_ttl_files,
            "within_ttl_bytes": within_ttl_bytes,
            "detail": (
                f"{stale_leftover_files} file(s) older than TTL + one sweep window; "
                f"{pending_sweep_files} pending the next sweep and {within_ttl_files} "
                f"within TTL are reported only"
            ),
        }
    )
    checks.append(
        {
            "name": "service_health",
            "passed": abort_reason is None,
            "evaluated": True,
            "abort_reason": abort_reason,
            "detail": "run finished without abort" if abort_reason is None else abort_reason,
        }
    )
    checks.append(
        {
            "name": "job_failures",
            "passed": failed_jobs == 0,
            "evaluated": True,
            "failed_jobs": failed_jobs,
            "detail": f"{failed_jobs} failed job(s); stable requires zero",
        }
    )
    checks.append(
        {
            "name": "health_responsiveness",
            "passed": health_p95_ms is not None and health_p95_ms <= 1000.0,
            "evaluated": health_p95_ms is not None,
            "health_p95_ms": None if health_p95_ms is None else round(health_p95_ms, 3),
            "limit_ms": 1000.0,
            "detail": (
                "no health samples"
                if health_p95_ms is None
                else f"health p95 {health_p95_ms:.3f} ms; limit 1000 ms"
            ),
        }
    )
    return {
        "stable": all(check["passed"] for check in checks if check.get("required", True)),
        "checks": checks,
        "thresholds": {
            "api_rss_growth_ratio": limits.api_rss_growth_ratio,
            "db_wal_growth_bytes": limits.db_wal_growth_bytes,
            "db_growth_per_job_bytes": limits.db_growth_per_job_bytes,
            "wal_after_checkpoint_bytes": limits.wal_after_checkpoint_bytes,
        },
        "rule": (
            "revised M4-R03: database growth is bounded per completed job, WAL must "
            "shrink after a TRUNCATE checkpoint, and DB integrity plus retention must "
            "hold. The legacy DB+WAL cap is reported but does not decide stability."
        ),
    }


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def checkpoint_database(data_dir: Path) -> dict[str, Any]:
    """Measure, checkpoint and integrity-check the soak database (M4-R03).

    Sizes are recorded before and after ``PRAGMA wal_checkpoint(TRUNCATE)`` so
    recoverable WAL space is distinguished from database growth. A failed
    integrity check is recorded, never hidden.
    """
    db_path = data_dir / "voxmancer.db"
    wal_path = data_dir / "voxmancer.db-wal"
    payload: dict[str, Any] = {
        "database_path_name": db_path.name,
        "available": db_path.is_file(),
        "db_bytes_before": _file_size(db_path),
        "wal_bytes_before": _file_size(wal_path),
        "integrity_ok": None,
        "integrity_result": None,
        "freelist_pages": None,
        "page_count": None,
        "page_size_bytes": None,
        "recoverable_bytes": None,
        "error": None,
    }
    if not db_path.is_file():
        payload["error"] = "database file not found after shutdown"
        return payload
    try:
        connection = sqlite3.connect(db_path)
        try:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()
            payload["integrity_result"] = str(integrity[0]) if integrity else None
            payload["integrity_ok"] = payload["integrity_result"] == "ok"
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            freelist = connection.execute("PRAGMA freelist_count").fetchone()
            page_count = connection.execute("PRAGMA page_count").fetchone()
            page_size = connection.execute("PRAGMA page_size").fetchone()
            payload["freelist_pages"] = int(freelist[0]) if freelist else None
            payload["page_count"] = int(page_count[0]) if page_count else None
            payload["page_size_bytes"] = int(page_size[0]) if page_size else None
            if payload["freelist_pages"] is not None and payload["page_size_bytes"]:
                payload["recoverable_bytes"] = (
                    payload["freelist_pages"] * payload["page_size_bytes"]
                )
        finally:
            connection.close()
    except sqlite3.Error as exc:
        payload["error"] = f"{type(exc).__name__}: {exc}"
    payload["db_bytes_after"] = _file_size(db_path)
    payload["wal_bytes_after"] = _file_size(wal_path)
    return payload


def inspect_data_dir(
    data_dir: Path,
    *,
    retention_audio_s: int,
    retention_artifact_s: int,
    sweep_grace_s: float = 0.0,
    now: float | None = None,
) -> dict[str, Any]:
    """Walk the temp data dir and classify leftover files against their TTL.

    A file past its TTL is not automatically a leak: the retention sweeper runs
    periodically (its interval is clamped to at least 30 s), so a file that
    expired between two sweeps legitimately still exists. Such files are
    ``pending_sweep`` (past TTL, within ``sweep_grace_s`` of one sweep interval);
    only files older than ``ttl + sweep_grace_s`` are ``stale``.

    ``tmp`` files are always stale beyond age zero: startup cleanup empties that
    directory and uploads remove their part file, so anything left after
    shutdown is a leak.
    """
    now_ts = time.time() if now is None else now
    specs = (
        ("audio", retention_audio_s, sweep_grace_s),
        ("artifacts", retention_artifact_s, sweep_grace_s),
        ("work", retention_artifact_s, sweep_grace_s),
        ("tmp", 0, 0.0),
    )
    dirs: dict[str, dict[str, Any]] = {}
    files: list[dict[str, Any]] = []
    for name, ttl, grace in specs:
        directory = data_dir / name
        total_bytes = 0
        stale_count = 0
        stale_bytes = 0
        pending_count = 0
        pending_bytes = 0
        within_count = 0
        within_bytes = 0
        entries = sorted(directory.glob("*")) if directory.is_dir() else []
        for path in entries:
            if not path.is_file():
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            age_s = max(0.0, now_ts - stat.st_mtime)
            total_bytes += stat.st_size
            if age_s <= ttl:
                within_count += 1
                within_bytes += stat.st_size
                bucket = "within_ttl"
            elif age_s <= ttl + grace:
                pending_count += 1
                pending_bytes += stat.st_size
                bucket = "pending_sweep"
            else:
                stale_count += 1
                stale_bytes += stat.st_size
                bucket = "stale"
            files.append(
                {
                    "dir": name,
                    "name": path.name,
                    "size_bytes": stat.st_size,
                    "age_s": round(age_s, 3),
                    "ttl_s": ttl,
                    "grace_s": grace,
                    "bucket": bucket,
                }
            )
        dirs[name] = {
            "count": stale_count + pending_count + within_count,
            "bytes": total_bytes,
            "stale_count": stale_count,
            "stale_bytes": stale_bytes,
            "pending_sweep_count": pending_count,
            "pending_sweep_bytes": pending_bytes,
            "within_ttl_count": within_count,
            "within_ttl_bytes": within_bytes,
        }

    return {
        "database_bytes": _file_size(data_dir / "voxmancer.db"),
        "wal_bytes": _file_size(data_dir / "voxmancer.db-wal"),
        "shm_bytes": _file_size(data_dir / "voxmancer.db-shm"),
        "dirs": dirs,
        "files": files,
        "stale_files": {
            "count": sum(entry["stale_count"] for entry in dirs.values()),
            "bytes": sum(entry["stale_bytes"] for entry in dirs.values()),
        },
        "pending_sweep_files": {
            "count": sum(entry["pending_sweep_count"] for entry in dirs.values()),
            "bytes": sum(entry["pending_sweep_bytes"] for entry in dirs.values()),
        },
        "within_ttl_files": {
            "count": sum(entry["within_ttl_count"] for entry in dirs.values()),
            "bytes": sum(entry["within_ttl_bytes"] for entry in dirs.values()),
        },
    }


def parse_ps_output(text: str, marker: str, *, own_pid: int | None = None) -> list[dict[str, Any]]:
    """Parse ``ps -eww -o pid=,args=`` output and keep lines containing ``marker``.

    A literal substring match (not a regex) is used so the unique temp data dir
    path cannot accidentally match unrelated processes.
    """
    if not marker:
        return []
    entries: list[dict[str, Any]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        pid_text, _, cmdline = line.partition(" ")
        if not pid_text.isdigit():
            continue
        pid = int(pid_text)
        if own_pid is not None and pid == own_pid:
            continue
        if marker not in cmdline:
            continue
        entries.append({"pid": pid, "cmdline": cmdline.strip()[:1000]})
    return entries


RESIDUAL_HINTS = ("crispasr", "diarization_worker")


def find_residual_processes(
    marker: str, *, ps_command: Sequence[str] = ("ps", "-eww", "-o", "pid=,args=")
) -> list[dict[str, Any]]:
    """Find inference processes whose command line contains the run marker.

    The observer and scenario scripts also carry the data directory in their
    arguments. They are part of the harness, not orphaned inference work, so
    only engine/diarization commands count as residuals.
    """
    try:
        completed = subprocess.run(
            list(ps_command), capture_output=True, text=True, timeout=5, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    entries = parse_ps_output(completed.stdout, marker, own_pid=os.getpid())
    return [entry for entry in entries if any(hint in entry["cmdline"] for hint in RESIDUAL_HINTS)]


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def terminate_residual(
    entries: Sequence[dict[str, Any]], *, grace_s: float = 2.0
) -> dict[str, Any]:
    """SIGTERM then SIGKILL processes that provably match this run's marker."""
    pids = [int(entry["pid"]) for entry in entries if int(entry["pid"]) != os.getpid()]
    sigterm: list[int] = []
    sigkill: list[int] = []
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
            sigterm.append(pid)
        except OSError:
            continue
    deadline = time.monotonic() + grace_s
    remaining = {pid for pid in pids if _pid_alive(pid)}
    while remaining and time.monotonic() < deadline:
        time.sleep(0.1)
        remaining = {pid for pid in remaining if _pid_alive(pid)}
    for pid in remaining:
        try:
            os.kill(pid, signal.SIGKILL)
            sigkill.append(pid)
        except OSError:
            continue
    return {"sigterm": sigterm, "sigkill": sigkill}


# --------------------------------------------------------------------------- #
# Fingerprint, manifest and environment
# --------------------------------------------------------------------------- #


def _utc_iso() -> str:
    return datetime.now(UTC).isoformat()


def default_run_id() -> str:
    return "soak-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def _loadavg() -> list[float] | None:
    try:
        return list(os.getloadavg())
    except OSError:
        return None


def _read_governor() -> str | None:
    try:
        return (
            Path("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor")
            .read_text(encoding="utf-8")
            .strip()
        )
    except OSError:
        return None


def _tool_version(tool: str) -> str | None:
    try:
        completed = subprocess.run(
            [tool, "-version"], capture_output=True, text=True, timeout=5, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = (completed.stdout or completed.stderr).strip().splitlines()
    return lines[0] if lines else None


def _sha256_or_none(path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        return sha256_file(Path(path))
    except OSError:
        return None


def build_soak_server_env(cfg: SoakConfig, data_dir: Path) -> dict[str, str]:
    """Disposable-server environment with the soak retention tuning applied."""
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
        timeout_s=cfg.engine_timeout_s,
    )
    environment.update(
        {
            "VOXMANCER_RETENTION_AUDIO_S": str(cfg.retention_audio_s),
            "VOXMANCER_RETENTION_ARTIFACT_S": str(cfg.retention_artifact_s),
            "VOXMANCER_RETENTION_SWEEP_S": str(cfg.retention_sweep_s),
        }
    )
    # M7.7 scenarios are opt-in through explicitly named SOAK variables. The
    # production defaults stay untouched and a plain soak still disables LLM
    # and diarization.
    scenario = {
        "VOXMANCER_SOAK_LLM_BASE_URL": "VOXMANCER_LLM_BASE_URL",
        "VOXMANCER_SOAK_LLM_MODEL": "VOXMANCER_LLM_MODEL",
        "VOXMANCER_SOAK_LLM_ALLOW_REMOTE": "VOXMANCER_LLM_ALLOW_REMOTE",
        "VOXMANCER_SOAK_LLM_TIMEOUT_S": "VOXMANCER_LLM_TIMEOUT_S",
        "VOXMANCER_SOAK_DIARIZATION_BACKEND": "VOXMANCER_DIARIZATION_BACKEND",
        "VOXMANCER_SOAK_DIARIZATION_SEGMENTATION_MODEL": (
            "VOXMANCER_DIARIZATION_SEGMENTATION_MODEL"
        ),
        "VOXMANCER_SOAK_DIARIZATION_EMBEDDING_MODEL": "VOXMANCER_DIARIZATION_EMBEDDING_MODEL",
        "VOXMANCER_SOAK_DIARIZATION_MAX_SPEAKERS": "VOXMANCER_DIARIZATION_MAX_SPEAKERS",
        "VOXMANCER_SOAK_DIARIZATION_MAX_DURATION_S": "VOXMANCER_DIARIZATION_MAX_DURATION_S",
        "VOXMANCER_CRISPASR_SHA256": "VOXMANCER_CRISPASR_SHA256",
    }
    for source, target in scenario.items():
        value = os.environ.get(source)
        if value is not None:
            environment[target] = value
    return environment


def _probe_engine(cfg: SoakConfig) -> tuple[str, str]:
    if cfg.fake:
        return "fake", "fake"
    if cfg.binary is None or cfg.model is None:
        raise SetupError("binary and model are required to probe the engine", code="missing_engine")
    engine = CrispAsrEngine(
        binary=Path(cfg.binary),
        model_path=Path(cfg.model),
        binary_sha256=os.environ.get("VOXMANCER_CRISPASR_SHA256") or None,
        model_id=cfg.model_label,
        threads=cfg.threads,
    )
    try:
        return engine.id, engine.version()
    except Exception:  # noqa: BLE001 - a version probe must never abort the run
        return engine.id, "unknown"


def build_manifest(
    cfg: SoakConfig,
    *,
    audio_sha: str,
    audio_duration: float,
    server_env: dict[str, str],
    created_at: str,
    argv: list[str],
    audio_variants: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    fake_note = "FAKE ENGINE: synthetic smoke data; not benchmark evidence. " if cfg.fake else ""
    return {
        "experiment_id": cfg.experiment_id,
        "run_id": cfg.run_id,
        "created_at": created_at,
        "hypothesis": cfg.hypothesis,
        "scenario": "soak",
        "systems": ["S1"],
        "fake": cfg.fake,
        "dataset": {
            "audio_name": cfg.audio.name,
            "sha256": audio_sha,
            "duration_s": round(audio_duration, 3),
            "variants": audio_variants or None,
        },
        "variables": {
            "engine": "fake" if cfg.fake else "crispasr-cli",
            "model": cfg.model_label,
            "quant": cfg.quant,
            "threads": cfg.threads,
            "language": cfg.language,
            "concurrency": cfg.concurrency,
            "interval_s": cfg.interval_s,
            "cancel_every": cfg.cancel_every,
            "cancel_delay_s": cfg.cancel_delay_s,
            "duration_s": cfg.duration_s,
            "retention_audio_s": cfg.retention_audio_s,
            "retention_artifact_s": cfg.retention_artifact_s,
            "retention_sweep_s": cfg.retention_sweep_s,
            "profile": "soak",
        },
        "controls": {
            "min_free_mib": cfg.min_free_mib,
            "abort_policy": "abort below min-free memory or if the server process dies",
            "sample_interval_s": cfg.sample_interval_s,
            "health_interval_s": cfg.health_interval_s,
            "cancellation": "every Nth submitted job is cancelled after cancel_delay_s",
            "governor_recorded": _read_governor() is not None,
        },
        "protocol_note": (
            "Protocol v0.2 soak default is 2 h; a shorter run is preliminary and "
            "must never be reported as 2 h evidence."
        ),
        "warmup": 1,
        "server_env": dict(server_env),
        "server_env_note": "VOXMANCER_DATA_DIR is a temporary directory removed after the run",
        "outputs": {
            "results": "results.jsonl",
            "samples": "samples.jsonl",
            "fingerprint": "fingerprint.json",
            "summary": "summary.json",
        },
        "command": argv,
        "notes": fake_note + cfg.notes,
    }


def build_fingerprint(
    cfg: SoakConfig,
    *,
    audio_sha: str,
    audio_duration: float,
    engine_id: str,
    engine_version: str,
    server_env: dict[str, str],
    created_at: str,
    argv: list[str],
    audio_variants: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "experiment_id": cfg.experiment_id,
        "run_id": cfg.run_id,
        "created_at": created_at,
        "fake": cfg.fake,
        "audio_variants": audio_variants or None,
        "host": {
            "cpu": cpu_model(),
            "ram_gib": mem_total_gib(),
            "kernel": platform.release(),
            "os": platform.platform(),
            "python": platform.python_version(),
        },
        "loadavg_start": _loadavg(),
        "engine": {
            "id": engine_id,
            "version": engine_version,
            "binary_sha256": _sha256_or_none(cfg.binary if not cfg.fake else None),
            "threads": cfg.threads,
            "max_concurrency": cfg.concurrency,
            "note": (
                "each concurrent job is a separate CLI process with its own model copy; "
                "RAM scales with concurrency and no GPU is involved"
            ),
        },
        "model": {
            "label": cfg.model_label,
            "path_name": Path(cfg.model).name if cfg.model is not None else None,
            "sha256": _sha256_or_none(cfg.model if not cfg.fake else None),
            "quant": cfg.quant,
        },
        "dataset": {
            "audio_name": cfg.audio.name,
            "sha256": audio_sha,
            "duration_s": round(audio_duration, 3),
            "variants": audio_variants or None,
        },
        "runtime": {
            "python": platform.python_version(),
            "ffmpeg": _tool_version("ffmpeg"),
            "ffprobe": _tool_version("ffprobe"),
            "omp_threads": os.environ.get("OMP_NUM_THREADS"),
        },
        "governor": _read_governor(),
        "gpu": gpu_fingerprint(),
        "server_env": dict(server_env),
        "command": argv,
    }


# --------------------------------------------------------------------------- #
# Summary
# --------------------------------------------------------------------------- #


def _wal_churn_bytes(samples: Sequence[dict[str, Any]]) -> int | None:
    values: list[float] = []
    for sample in samples:
        data = sample.get("data_dir_bytes") or {}
        wal = data.get("wal")
        if wal is not None:
            values.append(float(wal))
    if not values:
        return None
    return int(max(values) - min(values))


def build_summary(
    cfg: SoakConfig,
    *,
    records: list[dict[str, Any]],
    samples: list[dict[str, Any]],
    health_ms: list[float],
    inspection: dict[str, Any],
    checkpoint: dict[str, Any],
    residual_processes: list[dict[str, Any]],
    terminated: dict[str, Any],
    abort_reason: str | None,
    engine_id: str,
    engine_version: str,
    audio_sha: str,
    audio_duration: float,
    server_env: dict[str, str],
    duration_s_actual: float,
) -> dict[str, Any]:
    counts = {
        "completed": sum(1 for record in records if record.get("status") == "completed"),
        "cancelled": sum(1 for record in records if record.get("status") == "cancelled"),
        "failed": sum(1 for record in records if record.get("status") == "failed"),
    }
    failure_codes: dict[str, int] = {}
    for record in records:
        if record.get("status") != "failed":
            continue
        code = str(record.get("error_code") or "unknown")
        failure_codes[code] = failure_codes.get(code, 0) + 1

    resources = aggregate_resources(samples)
    slopes = aggregate_slopes(samples)
    api_rss = resources["api_rss_bytes"]
    db_wal = resources["db_wal_bytes"]
    db = resources.get("db_bytes") or {
        "first": None,
        "last": None,
        "min": None,
        "max": None,
    }
    wal = resources.get("wal_bytes") or {
        "first": None,
        "last": None,
        "min": None,
        "max": None,
    }
    health_p95 = percentile(health_ms, 0.95) if health_ms else None
    verdict = stability_verdict(
        api_rss_first=api_rss["first"],
        api_rss_last=api_rss["last"],
        db_wal_first=db_wal["first"],
        db_wal_last=db_wal["last"],
        wal_peak_churn_bytes=_wal_churn_bytes(samples),
        db_first=db["first"],
        db_last=db["last"],
        wal_first=wal["first"],
        wal_last=wal["last"],
        completed_jobs=counts["completed"],
        wal_after_checkpoint_bytes=checkpoint.get("wal_bytes_after"),
        integrity_ok=checkpoint.get("integrity_ok"),
        retention_ok=inspection["stale_files"]["count"] == 0,
        residual_processes=len(residual_processes),
        stale_leftover_files=inspection["stale_files"]["count"],
        pending_sweep_files=inspection["pending_sweep_files"]["count"],
        within_ttl_files=inspection["within_ttl_files"]["count"],
        within_ttl_bytes=inspection["within_ttl_files"]["bytes"],
        failed_jobs=counts["failed"],
        health_p95_ms=health_p95,
        abort_reason=abort_reason,
    )

    limitations: list[str] = []
    if cfg.fake:
        limitations.append("FAKE ENGINE: synthetic smoke data; not benchmark evidence.")
    if duration_s_actual < PROTOCOL_DEFAULT_DURATION_S:
        limitations.append(
            f"Preliminary: ran {duration_s_actual:.0f} s; the protocol default soak is "
            f"{PROTOCOL_DEFAULT_DURATION_S} s (2 h). This is not 2 h evidence."
        )
    if max(cfg.retention_audio_s, cfg.retention_artifact_s) >= cfg.duration_s:
        limitations.append(
            "Retention TTLs are not shorter than the requested window, so files may "
            "not reach expiry; data-directory growth in this run mostly reflects "
            "retention accumulation, not a leak."
        )
    limitations.append(
        "The retention sweeper clamps its interval to at least 30 s regardless of "
        "VOXMANCER_RETENTION_SWEEP_S."
    )
    if abort_reason is not None:
        limitations.append(f"Run aborted early ({abort_reason}); the window is shorter.")

    return {
        "experiment_id": cfg.experiment_id,
        "run_id": cfg.run_id,
        "scenario": "soak",
        "generated_at": _utc_iso(),
        "fake": cfg.fake,
        "engine": {
            "id": engine_id,
            "version": engine_version,
            "threads": cfg.threads,
            "concurrency": cfg.concurrency,
        },
        "audio": {
            "name": cfg.audio.name,
            "sha256": audio_sha,
            "duration_s": round(audio_duration, 3),
        },
        "duration_s_requested": cfg.duration_s,
        "duration_s_actual": round(duration_s_actual, 3),
        "throughput_audio_s_per_wall_s": (
            round(
                sum(
                    float(record.get("audio_seconds") or 0.0)
                    for record in records
                    if record.get("status") == "completed"
                )
                / duration_s_actual,
                3,
            )
            if duration_s_actual > 0
            else None
        ),
        "concurrency": cfg.concurrency,
        "interval_s": cfg.interval_s,
        "cancel_every": cfg.cancel_every,
        "cancel_delay_s": cfg.cancel_delay_s,
        "jobs": {
            "submitted": sum(1 for record in records if record.get("http_status") == 202),
            "attempted": len(records),
            "completed": counts["completed"],
            "cancelled": counts["cancelled"],
            "failed": counts["failed"],
            "cancel_scheduled": sum(1 for record in records if record.get("cancel_scheduled")),
            "failure_codes": dict(sorted(failure_codes.items())),
        },
        "health_ms": {
            "n": len(health_ms),
            "p50": _round(percentile(health_ms, 0.50), 3),
            "p95": _round(percentile(health_ms, 0.95), 3),
            "p99": _round(percentile(health_ms, 0.99), 3),
        },
        "resources": resources,
        "slopes_per_minute": slopes,
        "database": checkpoint,
        "retention": {
            "audio_s": cfg.retention_audio_s,
            "artifact_s": cfg.retention_artifact_s,
            "sweep_s": cfg.retention_sweep_s,
            "effective_sweep_s": max(30, cfg.retention_sweep_s),
            "database_bytes": inspection["database_bytes"],
            "wal_bytes": inspection["wal_bytes"],
            "shm_bytes": inspection["shm_bytes"],
            "dirs": inspection["dirs"],
            "stale_files": inspection["stale_files"],
            "pending_sweep_files": inspection["pending_sweep_files"],
            "within_ttl_files": inspection["within_ttl_files"],
        },
        "residual": {
            "processes": residual_processes,
            "terminated": terminated,
        },
        "abort_reason": abort_reason,
        "stable": verdict["stable"],
        "stability": verdict,
        "server_env": dict(server_env),
        "loadavg_end": _loadavg(),
        "limitations": limitations,
        "notes": ("FAKE ENGINE: synthetic smoke data; not benchmark evidence. " if cfg.fake else "")
        + cfg.notes,
    }


def _round(value: float | None, digits: int = 4) -> float | None:
    return None if value is None else round(value, digits)


# --------------------------------------------------------------------------- #
# Sampling
# --------------------------------------------------------------------------- #


def _empty_sample() -> dict[str, Any]:
    return {
        "t_s": None,
        "fake": None,
        "cpu_utilization": None,
        "api_rss_bytes": None,
        "inference_rss_bytes": None,
        "inference_pss_bytes": None,
        "inference_processes": None,
        "memory_available_bytes": None,
        "temperature_celsius_max": None,
        "queue_depth": None,
        "inference_in_flight": None,
        "data_dir_bytes": None,
        "db_wal_bytes": None,
        "db_bytes": None,
        "wal_bytes": None,
        "data_dir_total_bytes": None,
        "jobs_by_status": {},
    }


def sample_from_system(payload: dict[str, Any]) -> dict[str, Any]:
    """Map ``/api/v1/system`` into a flat sample; missing values stay ``None``."""
    resources = payload.get("resources") or {}
    memory = resources.get("memory") or {}
    disk = resources.get("disk") or {}
    data = disk.get("data_dir_bytes") or None
    sample = _empty_sample()
    temperatures = resources.get("temperature_celsius") or []
    if temperatures:
        sample["temperature_celsius_max"] = max(
            (
                float(item.get("celsius"))
                for item in temperatures
                if item.get("celsius") is not None
            ),
            default=None,
        )
    sample.update(
        {
            "cpu_utilization": resources.get("cpu_utilization"),
            "api_rss_bytes": resources.get("process_rss_bytes"),
            "inference_rss_bytes": resources.get("inference_rss_bytes"),
            "memory_available_bytes": memory.get("available_bytes"),
            "queue_depth": payload.get("queue_depth"),
        }
    )
    if data:
        sample["data_dir_bytes"] = {kind: data.get(kind) for kind in DATA_DIR_KINDS}
        database = data.get("database")
        wal = data.get("wal")
        if database is not None or wal is not None:
            sample["db_wal_bytes"] = (database or 0) + (wal or 0)
        sample["db_bytes"] = database
        sample["wal_bytes"] = wal
        sample["data_dir_total_bytes"] = data.get("total")
    return sample


async def _sleep_or_stop(stop: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except TimeoutError:
        pass


def sample_inference_processes(marker: str) -> dict[str, Any]:
    """Sum RSS/PSS of live processes whose cmdline contains the run marker.

    The API exposes aggregate child RSS, but not PSS and not the process count.
    This independent read is cheap and is recorded per sample so the soak can
    distinguish a leaked process from normal churn.
    """
    rss = 0
    pss = 0
    count = 0
    pss_available = False
    try:
        entries = list(Path("/proc").iterdir())
    except OSError:
        return {"count": None, "rss_bytes": None, "pss_bytes": None}
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            cmdline = (
                (entry / "cmdline")
                .read_bytes()
                .replace(b"\x00", b" ")
                .decode("utf-8", errors="replace")
            )
        except OSError:
            continue
        if marker not in cmdline:
            continue
        count += 1
        try:
            status = (entry / "status").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in status.splitlines():
            if line.startswith("VmRSS:"):
                rss += int(line.split()[1]) * 1024
                break
        try:
            rollup = (entry / "smaps_rollup").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in rollup.splitlines():
            if line.startswith("Pss:"):
                pss += int(line.split()[1]) * 1024
                pss_available = True
                break
    return {
        "count": count,
        "rss_bytes": rss,
        "pss_bytes": pss if pss_available else None,
    }


async def _collect_samples(
    client: httpx.AsyncClient,
    cfg: SoakConfig,
    *,
    state: LoadState,
    samples: list[dict[str, Any]],
    sink: TextIO,
    alive: Callable[[], bool],
    marker: str,
) -> None:
    while not state.stop.is_set():
        sample = _empty_sample()
        try:
            response = await client.get("/api/v1/system")
            response.raise_for_status()
            sample = sample_from_system(response.json())
            inference = sample_inference_processes(marker)
            sample["inference_processes"] = inference["count"]
            if inference["count"]:
                sample["inference_pss_bytes"] = inference["pss_bytes"]
                if inference["rss_bytes"] is not None:
                    sample["inference_rss_bytes"] = inference["rss_bytes"]
            else:
                # No live inference process: keep the API's null + reason
                # semantics instead of writing a misleading 0.
                sample["inference_pss_bytes"] = None
            metrics = await client.get("/metrics")
            if metrics.status_code == 200:
                parsed = parse_prometheus_samples(metrics.text)
                sample["inference_in_flight"] = sum_metric(parsed, "voxmancer_inference_in_flight")
                sample["jobs_by_status"] = sum_metric_by_label(
                    parsed, "voxmancer_jobs_total", "status"
                )
        except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
            sample["error"] = f"{type(exc).__name__}: {exc}"
        sample["fake"] = cfg.fake
        sample["t_s"] = round(time.perf_counter() - state.t0, 3)
        samples.append(sample)
        sink.write(json.dumps(sample, ensure_ascii=False) + "\n")
        sink.flush()

        observed_free = None
        if sample.get("memory_available_bytes") is not None:
            observed_free = float(sample["memory_available_bytes"]) / (1024 * 1024)
        abort, reason = safety_verdict(observed_free, cfg.min_free_mib, alive())
        if abort and state.abort_reason is None:
            state.abort_reason = reason
        await _sleep_or_stop(state.stop, cfg.sample_interval_s)


async def _probe_health(
    client: httpx.AsyncClient,
    cfg: SoakConfig,
    *,
    state: LoadState,
    observations_ms: list[float],
) -> None:
    while not state.stop.is_set():
        started = time.perf_counter()
        try:
            response = await client.get("/health")
            if response.status_code == 200:
                observations_ms.append(round((time.perf_counter() - started) * 1000.0, 3))
        except httpx.HTTPError:
            pass
        await _sleep_or_stop(state.stop, cfg.health_interval_s)


# --------------------------------------------------------------------------- #
# Job driving
# --------------------------------------------------------------------------- #


def make_job_record(cfg: SoakConfig, ordinal: int, audio_name: str | None = None) -> dict[str, Any]:
    """One ``results.jsonl`` line before the job runs; failures stay first-class."""
    return {
        "audio_name": audio_name or cfg.audio.name,
        "experiment_id": cfg.experiment_id,
        "run_id": cfg.run_id,
        "scenario": "soak",
        "fake": cfg.fake,
        "ordinal": ordinal,
        "cancel_scheduled": should_cancel(ordinal, cfg.cancel_every),
        "job_id": None,
        "status": "submitted",
        "terminal_status": None,
        "cancel_requested": False,
        "cancel_accepted": None,
        "http_status": None,
        "submit_s": None,
        "cancel_s": None,
        "wall_s": None,
        "audio_seconds": None,
        "submitted_at_s": None,
        "error_code": None,
        "error_reason": None,
    }


async def _request_cancel(client: httpx.AsyncClient, job_id: str) -> bool:
    try:
        response = await client.post(f"/api/v1/jobs/{job_id}/cancel")
    except httpx.HTTPError:
        return False
    return response.status_code in {200, 202}


async def _get_job(client: httpx.AsyncClient, job_id: str) -> dict[str, Any] | None:
    try:
        response = await client.get(f"/api/v1/jobs/{job_id}")
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError):
        return None


async def _run_one_job(
    client: httpx.AsyncClient,
    cfg: SoakConfig,
    *,
    record: dict[str, Any],
    audio_name: str,
    audio_bytes: bytes,
    audio_seconds: float,
    state: LoadState,
    alive: Callable[[], bool],
) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        files = {"file": (audio_name, audio_bytes, "audio/wav")}
        data = {"language": cfg.language, "word_timestamps": "true"}
        try:
            response = await client.post("/api/v1/jobs", files=files, data=data)
        except httpx.HTTPError as exc:
            record["error_code"] = "client_error"
            record["error_reason"] = f"{type(exc).__name__}: {exc}"
            return record
        record["http_status"] = response.status_code
        if response.status_code != 202:
            record["error_code"] = f"http_{response.status_code}"
            record["error_reason"] = response.text[:300]
            return record
        try:
            job_id = str(response.json()["id"])
        except (ValueError, KeyError, TypeError) as exc:
            record["error_code"] = "invalid_response"
            record["error_reason"] = f"{type(exc).__name__}: {exc}"
            return record
        record["job_id"] = job_id
        record["submit_s"] = round(time.perf_counter() - started, 4)
        record["submitted_at_s"] = round(started - state.t0, 3)

        cancel_at = started + cfg.cancel_delay_s if record["cancel_scheduled"] else None
        deadline = started + cfg.timeout_s
        while True:
            if not alive():
                record["status"] = "failed"
                record["error_code"] = "server_died"
                record["error_reason"] = "the server process exited while the job ran"
                return record
            cancel_due = cancel_at is not None and time.perf_counter() >= cancel_at
            if (cancel_due or state.finalizing) and not record["cancel_requested"]:
                sent = time.perf_counter()
                record["cancel_requested"] = True
                record["cancel_accepted"] = await _request_cancel(client, job_id)
                record["cancel_s"] = round(sent - started, 4)
            payload = await _get_job(client, job_id)
            if payload is not None:
                status = str(payload.get("status"))
                record["terminal_status"] = status
                if status == "completed":
                    record["status"] = "completed"
                    duration = payload.get("audio_duration_s")
                    record["audio_seconds"] = duration if duration is not None else audio_seconds
                    return record
                if status in {"failed", "cancelled"}:
                    record["status"] = status
                    record["error_code"] = (
                        "cancelled" if status == "cancelled" else payload.get("error_code")
                    )
                    record["error_reason"] = payload.get("error_message")
                    return record
            if time.perf_counter() >= deadline:
                await _request_cancel(client, job_id)
                record["status"] = "failed"
                record["error_code"] = "client_timeout"
                record["error_reason"] = f"job did not finish within {cfg.timeout_s:.0f} s"
                return record
            await asyncio.sleep(cfg.poll_interval_s)
    finally:
        record["wall_s"] = round(time.perf_counter() - started, 4)


def _finalize_record(record: dict[str, Any]) -> None:
    if record.get("status") not in TERMINAL_JOB_STATUSES:
        record["status"] = "failed"
        record["error_code"] = record.get("error_code") or "unknown"
    for key in ("submit_s", "cancel_s", "wall_s", "submitted_at_s"):
        value = record.get(key)
        if value is not None:
            record[key] = round(float(value), 4)


def _write_line(sink: TextIO, payload: dict[str, Any]) -> None:
    sink.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sink.flush()


async def _drive_load(
    client: httpx.AsyncClient,
    cfg: SoakConfig,
    *,
    state: LoadState,
    audio_variants: list[dict[str, Any]],
    alive: Callable[[], bool],
    results_sink: TextIO,
    stream: TextIO,
) -> list[dict[str, Any]]:
    """Keep up to ``concurrency`` jobs in flight, refilling after each completion."""
    end = state.t0 + cfg.duration_s
    inflight: dict[asyncio.Task[Any], dict[str, Any]] = {}
    records: list[dict[str, Any]] = []
    submitted = 0
    last_submit = -1e9
    submit_now = True

    def reap() -> None:
        nonlocal submit_now
        for task in [task for task in inflight if task.done()]:
            record = inflight.pop(task)
            try:
                record = task.result()
            except asyncio.CancelledError:
                record["status"] = "failed"
                record["error_code"] = record.get("error_code") or "cancelled_by_harness"
            _finalize_record(record)
            records.append(record)
            _write_line(results_sink, record)
            print(
                f"[job {record['ordinal']}] {record['status']} wall={record['wall_s']}s",
                file=stream,
            )
            submit_now = True

    while True:
        now = time.perf_counter()
        reap()
        if state.abort_reason is not None:
            break
        if (
            now < end
            and len(inflight) < cfg.concurrency
            and (submit_now or now - last_submit >= cfg.interval_s)
        ):
            submitted += 1
            variant = audio_variants[(submitted - 1) % len(audio_variants)]
            record = make_job_record(cfg, submitted, audio_name=variant["name"])
            record["audio_variant"] = variant["label"]
            record["audio_seconds"] = round(float(variant["duration_s"]), 3)
            task = asyncio.create_task(
                _run_one_job(
                    client,
                    cfg,
                    record=record,
                    audio_name=variant["name"],
                    audio_bytes=variant["bytes"],
                    audio_seconds=float(variant["duration_s"]),
                    state=state,
                    alive=alive,
                )
            )
            inflight[task] = record
            last_submit = now
            # Fill every free slot at start and after a completion; only fall
            # back to interval spacing once the pool is full again.
            submit_now = len(inflight) < cfg.concurrency
            continue
        if now >= end:
            break
        await asyncio.sleep(min(cfg.poll_interval_s, max(0.0, end - now)))

    if inflight:
        state.finalizing = True
        deadline = time.perf_counter() + cfg.drain_timeout_s
        while inflight and time.perf_counter() < deadline:
            reap()
            if not inflight:
                break
            await asyncio.sleep(cfg.poll_interval_s)
    while inflight:
        task = next(iter(inflight))
        record = inflight.pop(task)
        if not task.done():
            task.cancel()
        try:
            result = await task
        except asyncio.CancelledError:
            result = record
        except Exception as exc:  # noqa: BLE001 - one job must not abort the run
            record["status"] = "failed"
            record["error_code"] = "harness_error"
            record["error_reason"] = f"{type(exc).__name__}: {exc}"
            result = record
        if result.get("status") not in TERMINAL_JOB_STATUSES:
            result["status"] = "failed"
            result["error_code"] = "harness_drain_timeout"
            result["error_reason"] = "job was not terminal after the drain window"
        _finalize_record(result)
        records.append(result)
        _write_line(results_sink, result)
    return records


async def _measure(
    cfg: SoakConfig,
    *,
    audio_variants: list[dict[str, Any]],
    base_url: str,
    handle: Any,
    marker: str,
    server_env: dict[str, str],  # noqa: ARG001 - kept for signature symmetry
    results_sink: TextIO,
    samples_sink: TextIO,
    stream: TextIO,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[float], str | None, float]:
    def alive() -> bool:
        return bool(handle.alive())

    timeout = httpx.Timeout(60.0, connect=10.0)
    limits = httpx.Limits(max_connections=max(10, cfg.concurrency + 4))
    samples: list[dict[str, Any]] = []
    health_ms: list[float] = []

    async with (
        httpx.AsyncClient(
            base_url=base_url, timeout=timeout, limits=limits, trust_env=False
        ) as app_client,
        httpx.AsyncClient(base_url=base_url, timeout=timeout, trust_env=False) as probe_client,
    ):
        warm_state = LoadState(t0=time.perf_counter())
        warm_variant = audio_variants[0]
        warm_record = make_job_record(cfg, 0, audio_name=warm_variant["name"])
        warm_record["cancel_scheduled"] = False
        await _run_one_job(
            app_client,
            cfg,
            record=warm_record,
            audio_name=warm_variant["name"],
            audio_bytes=warm_variant["bytes"],
            audio_seconds=float(warm_variant["duration_s"]),
            state=warm_state,
            alive=alive,
        )
        if warm_record["status"] != "completed":
            raise SetupError(
                f"warmup job failed ({warm_record.get('error_code')}: "
                f"{warm_record.get('error_reason')})",
                code="warmup_failed",
            )

        state = LoadState(t0=time.perf_counter())
        sampler = asyncio.create_task(
            _collect_samples(
                probe_client,
                cfg,
                state=state,
                samples=samples,
                sink=samples_sink,
                alive=alive,
                marker=marker,
            )
        )
        prober = asyncio.create_task(
            _probe_health(probe_client, cfg, state=state, observations_ms=health_ms)
        )
        try:
            records = await _drive_load(
                app_client,
                cfg,
                state=state,
                audio_variants=audio_variants,
                alive=alive,
                results_sink=results_sink,
                stream=stream,
            )
        finally:
            state.stop.set()
            await asyncio.gather(sampler, prober, return_exceptions=True)
    duration_actual = time.perf_counter() - state.t0
    return records, samples, health_ms, state.abort_reason, duration_actual


# --------------------------------------------------------------------------- #
# Artifacts and runner
# --------------------------------------------------------------------------- #


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _validate_inputs(cfg: SoakConfig) -> None:
    for path in cfg.audios or [cfg.audio]:
        if not path.is_file():
            raise SetupError(f"audio file not found: {path}", code="audio_missing")
    if cfg.duration_s <= 0:
        raise SetupError("--duration-s must be positive", code="invalid_duration")
    if cfg.concurrency < 1:
        raise SetupError("--concurrency must be >= 1", code="invalid_concurrency")
    if cfg.interval_s <= 0:
        raise SetupError("--interval-s must be positive", code="invalid_interval")
    if cfg.cancel_every < 0:
        raise SetupError("--cancel-every must be >= 0", code="invalid_cancel_every")
    if cfg.retention_audio_s < 0 or cfg.retention_artifact_s < 0:
        raise SetupError("retention TTLs must be >= 0", code="invalid_retention")
    if cfg.port < 1 or cfg.port > 65535:
        raise SetupError("--port must be within 1..65535", code="invalid_port")
    if not cfg.fake:
        if cfg.binary is None or not Path(cfg.binary).is_file():
            raise SetupError("--binary is required and must exist", code="binary_missing")
        if cfg.model is None or not Path(cfg.model).is_file():
            raise SetupError("--model is required and must exist", code="model_missing")


def run_harness(
    cfg: SoakConfig, *, argv: list[str] | None = None, stream: TextIO | None = None
) -> int:
    out = stream or sys.stdout
    command = argv if argv is not None else list(sys.argv)
    _validate_inputs(cfg)

    run_dir = Path(cfg.out) / cfg.run_id
    if run_dir.exists() and any(run_dir.iterdir()) and not cfg.force:
        raise SetupError(
            f"run directory is not empty: {run_dir} (use --force to overwrite)",
            code="run_dir_not_empty",
        )
    run_dir.mkdir(parents=True, exist_ok=True)

    audio_variants: list[dict[str, Any]] = []
    for path in cfg.audios or [cfg.audio]:
        try:
            info = probe(path)
        except Exception as exc:  # noqa: BLE001 - ffprobe failures are setup errors
            raise SetupError(
                f"cannot probe audio {path}: {type(exc).__name__}: {exc}",
                code="audio_invalid",
            ) from exc
        audio_variants.append(
            {
                "label": path.stem,
                "name": path.name,
                "path": str(path),
                "sha256": sha256_file(path),
                "duration_s": info.duration_s,
                "bytes": path.read_bytes(),
            }
        )
    audio_sha = audio_variants[0]["sha256"]
    audio_duration = float(audio_variants[0]["duration_s"])
    engine_id, engine_version = _probe_engine(cfg)

    tmp_parent = Path(os.environ.get("VOXMANCER_BENCH_TMP", "/tmp"))
    data_dir = Path(tempfile.mkdtemp(prefix="voxmancer-m4-soak-", dir=str(tmp_parent)))
    (run_dir / "data-dir.txt").write_text(str(data_dir) + "\n", encoding="utf-8")
    (run_dir / "data-dir.txt").chmod(0o600)
    created_at = _utc_iso()
    server_env = build_soak_server_env(cfg, data_dir)
    base_url = f"http://127.0.0.1:{cfg.port}"
    migration = subprocess.run(
        [sys.executable, "-m", "voxmancer", "db", "upgrade"],
        cwd=str(REPO_ROOT),
        env={**os.environ, **server_env},
        capture_output=True,
        text=True,
        check=False,
    )
    (run_dir / "migration.log").write_text(migration.stdout + migration.stderr, encoding="utf-8")
    if migration.returncode != 0:
        raise SetupError(
            "the soak database migration failed; see migration.log",
            code="migration_failed",
        )

    _write_json(
        run_dir / "manifest.json",
        build_manifest(
            cfg,
            audio_sha=audio_sha,
            audio_duration=audio_duration,
            server_env=server_env,
            created_at=created_at,
            argv=command,
            audio_variants=[
                {key: value for key, value in variant.items() if key != "bytes"}
                for variant in audio_variants
            ],
        ),
    )
    _write_json(
        run_dir / "fingerprint.json",
        build_fingerprint(
            cfg,
            audio_sha=audio_sha,
            audio_duration=audio_duration,
            engine_id=engine_id,
            engine_version=engine_version,
            server_env=server_env,
            created_at=created_at,
            argv=command,
            audio_variants=[
                {key: value for key, value in variant.items() if key != "bytes"}
                for variant in audio_variants
            ],
        ),
    )

    handle: Any = None
    records: list[dict[str, Any]] = []
    samples: list[dict[str, Any]] = []
    health_ms: list[float] = []
    abort_reason: str | None = None
    duration_actual = 0.0
    residual: list[dict[str, Any]] = []
    terminated: dict[str, Any] = {}
    inspection: dict[str, Any] | None = None
    checkpoint: dict[str, Any] = {}
    try:
        handle = start_server(cfg, data_dir, server_env)
        if not wait_healthy(handle, cfg.port, cfg.startup_timeout_s):
            raise SetupError(
                "the server did not become healthy; log tail:\n" + handle.log_tail(),
                code="server_unhealthy",
            )
        with (
            (run_dir / "results.jsonl").open("w", encoding="utf-8") as results_sink,
            (run_dir / "samples.jsonl").open("w", encoding="utf-8") as samples_sink,
        ):
            records, samples, health_ms, abort_reason, duration_actual = asyncio.run(
                _measure(
                    cfg,
                    audio_variants=audio_variants,
                    base_url=base_url,
                    handle=handle,
                    marker=str(data_dir),
                    server_env=server_env,
                    results_sink=results_sink,
                    samples_sink=samples_sink,
                    stream=out,
                )
            )
        handle.stop(cfg.shutdown_timeout_s)
        handle = None

        marker = str(data_dir)
        residual = find_residual_processes(marker)
        if residual:
            terminated = terminate_residual(residual)
            time.sleep(1.0)
            residual = find_residual_processes(marker)
        checkpoint = checkpoint_database(data_dir)
        inspection = inspect_data_dir(
            data_dir,
            retention_audio_s=cfg.retention_audio_s,
            retention_artifact_s=cfg.retention_artifact_s,
            sweep_grace_s=float(max(30, cfg.retention_sweep_s)),
            now=time.time(),
        )
    finally:
        if handle is not None:
            handle.stop(cfg.shutdown_timeout_s)
        if cfg.keep_data_dir:
            # M7.7 keeps the data directory for the post-run backup, restore and
            # integrity evidence. The path is also recorded in data-dir.txt.
            print(f"kept data directory: {data_dir}", file=out)
        else:
            shutil.rmtree(data_dir, ignore_errors=True)

    if inspection is None:
        raise SetupError("data directory inspection did not run", code="inspection_failed")

    summary = build_summary(
        cfg,
        records=records,
        samples=samples,
        health_ms=health_ms,
        inspection=inspection,
        checkpoint=checkpoint,
        residual_processes=residual,
        terminated=terminated,
        abort_reason=abort_reason,
        engine_id=engine_id,
        engine_version=engine_version,
        audio_sha=audio_sha,
        audio_duration=audio_duration,
        server_env=server_env,
        duration_s_actual=duration_actual,
    )
    _write_json(run_dir / "summary.json", summary)

    fingerprint_path = run_dir / "fingerprint.json"
    try:
        fingerprint = json.loads(fingerprint_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        fingerprint = {}
    if isinstance(fingerprint, dict):
        fingerprint["loadavg_end"] = summary["loadavg_end"]
        _write_json(fingerprint_path, fingerprint)

    jobs = summary["jobs"]
    print(
        f"done: {jobs['completed']} completed, {jobs['cancelled']} cancelled, "
        f"{jobs['failed']} failed of {jobs['attempted']} attempted; "
        f"stable={summary['stable']} -> {run_dir}",
        file=out,
    )
    return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def _positive_int(raw: str) -> int:
    value = int(raw)
    if value < 1:
        raise argparse.ArgumentTypeError("must be >= 1")
    return value


def _non_negative_int(raw: str) -> int:
    value = int(raw)
    if value < 0:
        raise argparse.ArgumentTypeError("must be >= 0")
    return value


def _positive_float(raw: str) -> float:
    value = float(raw)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return value


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Controlled M4.8 soak harness")
    parser.add_argument("--binary", type=Path, default=None, help="path to the crispasr binary")
    parser.add_argument("--model", type=Path, default=None, help="path to the GGUF model")
    parser.add_argument("--model-label", default="nano")
    parser.add_argument("--quant", default="q4_k")
    parser.add_argument(
        "--audio",
        type=Path,
        action="append",
        required=True,
        help="audio file; repeat to cycle short/medium/long jobs",
    )
    parser.add_argument("--language", default="es")
    parser.add_argument("--duration-s", type=_positive_float, default=600.0)
    parser.add_argument("--concurrency", type=_positive_int, default=2)
    parser.add_argument("--interval-s", type=_positive_float, default=5.0)
    parser.add_argument("--cancel-every", type=_non_negative_int, default=4)
    parser.add_argument("--cancel-delay-s", type=_positive_float, default=1.0)
    parser.add_argument("--retention-audio-s", type=_non_negative_int, default=60)
    parser.add_argument("--retention-artifact-s", type=_non_negative_int, default=60)
    parser.add_argument("--retention-sweep-s", type=_non_negative_int, default=10)
    parser.add_argument("--threads", type=_positive_int, default=4)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_ROOT / "M4-E09")
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--experiment-id", default="M4-E09")
    parser.add_argument("--hypothesis", default="H8")
    parser.add_argument("--fake", action="store_true", help="run the deterministic fake engine")
    parser.add_argument("--fake-delay-s", type=float, default=0.0)
    parser.add_argument("--port", type=_positive_int, default=8098)
    parser.add_argument("--timeout-s", type=_positive_float, default=3600.0)
    parser.add_argument("--engine-timeout-s", type=_positive_float, default=3600.0)
    parser.add_argument("--min-free-mib", type=_positive_float, default=DEFAULT_MIN_FREE_MIB)
    parser.add_argument("--sample-interval-s", type=_positive_float, default=2.0)
    parser.add_argument("--health-interval-s", type=_positive_float, default=1.0)
    parser.add_argument("--drain-timeout-s", type=_positive_float, default=60.0)
    parser.add_argument("--startup-timeout-s", type=_positive_float, default=60.0)
    parser.add_argument("--poll-interval-s", type=_positive_float, default=0.2)
    parser.add_argument("--force", action="store_true")
    parser.add_argument(
        "--keep-data-dir", action="store_true", help="keep the disposable data directory (M7.7)"
    )
    parser.add_argument("--notes", default="")
    return parser.parse_args(argv)


def _config_from_args(args: argparse.Namespace) -> SoakConfig:
    run_id = args.run_id or default_run_id()
    if "/" in run_id or "\\" in run_id or run_id in {".", ".."}:
        raise SetupError("--run-id must be a single directory name", code="invalid_run_id")
    return SoakConfig(
        audio=args.audio[0],
        audios=list(args.audio),
        duration_s=args.duration_s,
        concurrency=args.concurrency,
        interval_s=args.interval_s,
        cancel_every=args.cancel_every,
        cancel_delay_s=args.cancel_delay_s,
        retention_audio_s=args.retention_audio_s,
        retention_artifact_s=args.retention_artifact_s,
        retention_sweep_s=args.retention_sweep_s,
        out=args.out,
        run_id=run_id,
        binary=args.binary,
        model=args.model,
        model_label=args.model_label,
        quant=args.quant,
        language=args.language,
        threads=args.threads,
        experiment_id=args.experiment_id,
        hypothesis=args.hypothesis,
        fake=args.fake,
        fake_delay_s=args.fake_delay_s,
        port=args.port,
        timeout_s=args.timeout_s,
        engine_timeout_s=args.engine_timeout_s,
        min_free_mib=args.min_free_mib,
        sample_interval_s=args.sample_interval_s,
        health_interval_s=args.health_interval_s,
        drain_timeout_s=args.drain_timeout_s,
        startup_timeout_s=args.startup_timeout_s,
        poll_interval_s=args.poll_interval_s,
        force=args.force,
        keep_data_dir=args.keep_data_dir,
        notes=args.notes,
    )


def main(argv: list[str] | None = None) -> int:
    raw = sys.argv[1:] if argv is None else argv
    args = _parse_args(raw)

    def _handle_signal(signum: int, frame: Any) -> None:  # noqa: ARG001
        raise KeyboardInterrupt

    try:
        signal.signal(signal.SIGTERM, _handle_signal)
    except (ValueError, OSError):
        pass

    try:
        cfg = _config_from_args(args)
        return run_harness(cfg, argv=[sys.executable, str(Path(__file__).resolve()), *raw])
    except SetupError as exc:
        print(f"error [{exc.code}]: {exc.message}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
