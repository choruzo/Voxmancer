#!/usr/bin/env python3
"""Reproducible M4.4 concurrency harness (protocol v0.2, experiment M4-E06).

Starts a disposable Voxmancer API server in a temporary data directory and
measures explicit bursts of 1..N simultaneous jobs: throughput, per-job
latency p50/p95/p99, health-probe responsiveness under load, and resource peaks
(CPU, API RSS, inference RSS, available RAM, queue depth, in-flight inferences,
job counts by status).

Honesty and safety rules:

- One concurrent job is one ``crispasr`` CLI process with its own copy of the
  model weights: RAM scales roughly linearly with the level and no GPU is used.
  This is a CPU experiment; the GPU section of the fingerprint uses the null
  provider and never invents availability.
- A level is aborted, and later levels skipped, when available memory drops
  below ``--min-free-mib`` or the server process dies. Jobs already submitted
  are cancelled through the API; nothing is OOM-killed.
- ``--fake`` runs the deterministic fake engine and labels every artifact
  ``"fake": true``. Those numbers are smoke data, never benchmark evidence.
- Failures are recorded with a stable code and are not retried silently.

Artifacts under ``<out>/<run_id>/``: ``manifest.json`` and ``fingerprint.json``
are written before measuring; ``results.jsonl`` (one line per job) and
``summary.json`` (per level and overall) afterwards.

Exit codes: ``0`` when every level finished (recorded failures included), ``2``
for setup errors (missing audio/binary/model, unhealthy server, non-empty run
directory).

Usage::

    python tools/bench/concurrency.py \\
      --binary /path/crispasr --model /path/nano-q4_k.gguf \\
      --model-label nano --quant q4_k --audio /path/spanish.wav \\
      --levels 1,2,4 --reps 3 --threads 4 \\
      --out benchmarks/m4/M4-E06 --run-id concurrency-20261210T120000Z
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

BENCH_DIR = Path(__file__).resolve().parent
REPO_ROOT = BENCH_DIR.parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(BENCH_DIR))

import httpx  # noqa: E402
from m4 import gpu_fingerprint  # noqa: E402
from run import cpu_model, mem_total_gib, percentile  # noqa: E402

from voxmancer.audio.probe import probe, sha256_file  # noqa: E402
from voxmancer.engines.crispasr import CrispAsrEngine  # noqa: E402

TERMINAL_STATUSES = {"completed", "failed", "cancelled"}
DEFAULT_OUT_ROOT = REPO_ROOT / "benchmarks" / "m4"
SATURATION_GAIN = 0.05
_LABEL_RE = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="([^"]*)"')


class SetupError(Exception):
    """A problem that prevents measuring; the harness exits with code 2."""

    def __init__(self, message: str, *, code: str = "setup_error") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass
class RunConfig:
    audio: Path
    levels: list[int]
    reps: int = 5
    warmups_per_level: int = 1
    threads: int = 4
    out: Path = DEFAULT_OUT_ROOT / "M4-E06"
    run_id: str = ""
    binary: Path | None = None
    model: Path | None = None
    model_label: str = "nano"
    quant: str = "q4_k"
    language: str = "es"
    experiment_id: str = "M4-E06"
    hypothesis: str = "H5"
    fake: bool = False
    port: int = 8097
    timeout_s: float = 3600.0
    min_free_mib: float = 1024.0
    poll_interval_s: float = 0.2
    sample_interval_s: float = 0.5
    health_interval_s: float = 0.2
    fake_delay_s: float = 0.0
    startup_timeout_s: float = 60.0
    shutdown_timeout_s: float = 30.0
    force: bool = False
    notes: str = ""


@dataclass
class BurstState:
    """Shared abort signal for one burst and its background samplers."""

    stop: asyncio.Event = field(default_factory=asyncio.Event)
    abort_reason: str | None = None


# --------------------------------------------------------------------------- #
# Pure helpers
# --------------------------------------------------------------------------- #


def parse_levels(raw: str) -> list[int]:
    """Parse ``1,2,4`` into a sorted, de-duplicated list of positive levels."""
    try:
        levels = sorted({int(part.strip()) for part in raw.split(",") if part.strip()})
    except ValueError as exc:
        raise ValueError(f"invalid levels '{raw}': expected comma-separated integers") from exc
    if not levels:
        raise ValueError("at least one concurrency level is required")
    if levels[0] < 1:
        raise ValueError("concurrency levels must be >= 1")
    return levels


def build_server_env(
    *,
    data_dir: Path,
    host: str,
    port: int,
    level_max: int,
    fake: bool,
    fake_delay_s: float = 0.0,
    binary: Path | None = None,
    model: Path | None = None,
    threads: int = 4,
    log_level: str = "warning",
    timeout_s: float = 3600.0,
) -> dict[str, str]:
    """Build the exact environment for the disposable server (no secrets)."""
    environment = {
        "VOXMANCER_DATA_DIR": str(data_dir),
        "VOXMANCER_HOST": host,
        "VOXMANCER_PORT": str(port),
        "VOXMANCER_AUTH_REQUIRED": "false",
        "VOXMANCER_TEST_MODE": "true",
        "VOXMANCER_LOG_LEVEL": log_level,
        "VOXMANCER_MAX_CONCURRENT_JOBS": str(level_max),
        "VOXMANCER_MAX_PENDING_JOBS": str(max(8, level_max * 2)),
    }
    if fake:
        environment.update(
            {
                "VOXMANCER_ENGINE": "fake",
                "VOXMANCER_ALLOW_FAKE_ENGINE": "true",
                "VOXMANCER_FAKE_DELAY_S": str(fake_delay_s),
            }
        )
        return environment
    if binary is None or model is None:
        raise ValueError("binary and model are required when the engine is not fake")
    environment.update(
        {
            "VOXMANCER_ENGINE": "crispasr-cli",
            "VOXMANCER_CRISPASR_BIN": str(binary),
            "VOXMANCER_CRISPASR_MODEL": str(model),
            "VOXMANCER_CRISPASR_THREADS": str(threads),
            "VOXMANCER_CRISPASR_MAX_CONCURRENCY": str(level_max),
            "VOXMANCER_CRISPASR_TIMEOUT_S": str(timeout_s),
            "VOXMANCER_INFERENCE_TIMEOUT_S": str(timeout_s),
        }
    )
    return environment


def safety_verdict(
    free_mib: float | None, min_free_mib: float, server_alive: bool
) -> tuple[bool, str | None]:
    """Decide whether a level must stop. ``(abort, reason)``."""
    if not server_alive:
        return True, "server_died"
    if free_mib is not None and free_mib < min_free_mib:
        return True, "low_memory"
    return False, None


def free_mib(proc_root: Path = Path("/proc")) -> float | None:
    """Available RAM in MiB from ``/proc/meminfo`` (``MemAvailable``)."""
    try:
        for line in (proc_root / "meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / 1024.0
    except (OSError, ValueError, IndexError):
        return None
    return None


def parse_prometheus_samples(text: str) -> list[tuple[str, dict[str, str], float]]:
    """Minimal Prometheus text-format parser: ``(name, labels, value)``."""
    samples: list[tuple[str, dict[str, str], float]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        head, _, value_text = stripped.rpartition(" ")
        try:
            value = float(value_text)
        except ValueError:
            continue
        name, brace, rest = head.partition("{")
        labels = dict(_LABEL_RE.findall(rest)) if brace else {}
        samples.append((name, labels, value))
    return samples


def sum_metric(samples: list[tuple[str, dict[str, str], float]], name: str) -> float | None:
    values = [value for sample_name, _, value in samples if sample_name == name]
    return sum(values) if values else None


def sum_metric_by_label(
    samples: list[tuple[str, dict[str, str], float]], name: str, label: str
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for sample_name, labels, value in samples:
        if sample_name != name or label not in labels:
            continue
        key = labels[label]
        totals[key] = totals.get(key, 0.0) + value
    return dict(sorted(totals.items()))


def make_job_record(
    *,
    experiment_id: str,
    run_id: str,
    level: int,
    rep: int,
    index: int,
    fake: bool = False,
    job_id: str | None = None,
    status: str = "failed",
    error_code: str | None = None,
    error_reason: str | None = None,
    http_status: int | None = None,
    submit_s: float | None = None,
    wall_s: float | None = None,
    audio_seconds: float | None = None,
) -> dict[str, Any]:
    """One ``results.jsonl`` line; failures are first-class records."""
    return {
        "experiment_id": experiment_id,
        "run_id": run_id,
        "scenario": "concurrency",
        "fake": fake,
        "level": level,
        "rep": rep,
        "index": index,
        "job_id": job_id,
        "status": status,
        "error_code": error_code,
        "error_reason": error_reason,
        "http_status": http_status,
        "submit_s": _round(submit_s, 4),
        "wall_s": _round(wall_s, 4),
        "audio_seconds": audio_seconds,
    }


def aggregate_level(
    *,
    level: int,
    rep: int,
    records: list[dict[str, Any]],
    samples: list[dict[str, Any]],
    health_ms: list[float],
    server_env: dict[str, str],
    min_free_mib: float,
    abort_reason: str | None = None,
) -> dict[str, Any]:
    """Per-level summary from raw job records and sampler output."""
    ok = [record for record in records if record.get("status") == "ok"]
    failed = [record for record in records if record.get("status") != "ok"]
    wall_values = [float(record["wall_s"]) for record in ok if record.get("wall_s") is not None]
    audio_seconds = sum(float(record.get("audio_seconds") or 0.0) for record in ok)
    burst_wall = max(wall_values) if wall_values else None
    throughput = audio_seconds / burst_wall if burst_wall else None

    failure_codes: dict[str, int] = {}
    for record in failed:
        code = str(record.get("error_code") or "unknown")
        failure_codes[code] = failure_codes.get(code, 0) + 1

    min_available_bytes = _min(samples, "memory_available_bytes")
    observed_free_mib = (
        None if min_available_bytes is None else round(min_available_bytes / (1024 * 1024), 1)
    )
    below_threshold = observed_free_mib is not None and observed_free_mib < min_free_mib

    return {
        "level": level,
        "rep": rep,
        "jobs": len(records),
        "jobs_ok": len(ok),
        "errors": len(failed),
        "failure_codes": dict(sorted(failure_codes.items())),
        "audio_seconds": _round(audio_seconds, 3),
        "wall_seconds_sum": _round(sum(wall_values), 3) if wall_values else None,
        "burst_wall_s": _round(burst_wall, 3),
        "throughput_audio_s_per_wall_s": _round(throughput, 3),
        "latency_s": _percentile_block(wall_values, 3),
        "health_ms": {"n": len(health_ms), **_percentile_block(health_ms, 3)},
        "resources": {
            "peak_cpu_utilization": _peak(samples, "cpu_utilization"),
            "peak_api_rss_bytes": _peak(samples, "api_rss_bytes"),
            "peak_inference_rss_bytes": _peak(samples, "inference_rss_bytes"),
            "min_memory_available_bytes": min_available_bytes,
            "peak_inference_in_flight": _peak(samples, "inference_in_flight"),
            "max_queue_depth": _peak(samples, "queue_depth"),
            "jobs_total_by_status": _last_status_counts(samples),
        },
        "min_free_mib_observed": observed_free_mib,
        "min_free_mib_threshold": min_free_mib,
        "safety_breached": below_threshold,
        "aborted": abort_reason is not None,
        "abort_reason": abort_reason,
        "server_env": dict(server_env),
    }


def saturation_level(levels: list[dict[str, Any]]) -> int | None:
    """First level whose mean throughput gain over the previous one is < 5 %.

    Returns ``None`` when throughput keeps growing across every measured level
    (the experiment has not found a saturation point yet).
    """
    by_level: dict[int, list[float]] = {}
    for item in levels:
        throughput = item.get("throughput_audio_s_per_wall_s")
        if throughput is None:
            continue
        by_level.setdefault(int(item["level"]), []).append(float(throughput))
    ordered = sorted(by_level)
    if len(ordered) < 2:
        return None
    previous = _mean(by_level[ordered[0]])
    for level in ordered[1:]:
        current = _mean(by_level[level])
        if previous is None or current is None:
            continue
        if current <= previous * (1 + SATURATION_GAIN):
            return level
        previous = current
    return None


def summarize(
    cfg: RunConfig,
    *,
    levels: list[dict[str, Any]],
    records: list[dict[str, Any]],
) -> dict[str, Any]:
    """Overall aggregates across every level; no metric is invented."""
    ok = [record for record in records if record.get("status") == "ok"]
    failed = [record for record in records if record.get("status") != "ok"]
    failure_codes: dict[str, int] = {}
    for record in failed:
        code = str(record.get("error_code") or "unknown")
        failure_codes[code] = failure_codes.get(code, 0) + 1

    min_available = _min_of(
        [item["resources"].get("min_memory_available_bytes") for item in levels]
    )
    return {
        "experiment_id": cfg.experiment_id,
        "run_id": cfg.run_id,
        "levels_measured": sorted({int(item["level"]) for item in levels if item["jobs"]}),
        "levels_aborted": [int(item["level"]) for item in levels if item["aborted"]],
        "jobs": len(records),
        "jobs_ok": len(ok),
        "errors": len(failed),
        "failure_codes": dict(sorted(failure_codes.items())),
        "audio_seconds": _round(sum(float(record.get("audio_seconds") or 0.0) for record in ok), 3),
        "peak_api_rss_bytes": _max_of(
            [item["resources"].get("peak_api_rss_bytes") for item in levels]
        ),
        "peak_inference_rss_bytes": _max_of(
            [item["resources"].get("peak_inference_rss_bytes") for item in levels]
        ),
        "peak_inference_in_flight": _max_of(
            [item["resources"].get("peak_inference_in_flight") for item in levels]
        ),
        "min_memory_available_bytes": min_available,
        "min_free_mib_observed": (
            None if min_available is None else round(min_available / (1024 * 1024), 1)
        ),
        "saturation": {
            "rule": "first level whose mean throughput gain vs the previous level is < 5 %",
            "level": saturation_level(levels),
        },
    }


# --------------------------------------------------------------------------- #
# Small numeric helpers
# --------------------------------------------------------------------------- #


def _round(value: float | None, digits: int = 4) -> float | None:
    return None if value is None else round(value, digits)


def _percentile_block(values: list[float], digits: int) -> dict[str, float | None]:
    return {
        "p50": _round(percentile(values, 0.50), digits),
        "p95": _round(percentile(values, 0.95), digits),
        "p99": _round(percentile(values, 0.99), digits),
    }


def _peak(samples: list[dict[str, Any]], key: str) -> float | int | None:
    values = [sample[key] for sample in samples if sample.get(key) is not None]
    return max(values) if values else None


def _min(samples: list[dict[str, Any]], key: str) -> int | float | None:
    values = [sample[key] for sample in samples if sample.get(key) is not None]
    return min(values) if values else None


def _max_of(values: list[Any]) -> Any:
    present = [value for value in values if value is not None]
    return max(present) if present else None


def _min_of(values: list[Any]) -> Any:
    present = [value for value in values if value is not None]
    return min(present) if present else None


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _last_status_counts(samples: list[dict[str, Any]]) -> dict[str, float]:
    for sample in reversed(samples):
        counts = sample.get("jobs_by_status")
        if counts:
            return dict(counts)
    return {}


# --------------------------------------------------------------------------- #
# Fingerprint and manifest
# --------------------------------------------------------------------------- #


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


def _utc_iso() -> str:
    return datetime.now(UTC).isoformat()


def default_run_id() -> str:
    return "concurrency-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def build_manifest(
    cfg: RunConfig,
    *,
    audio_sha: str,
    audio_duration: float,
    server_env: dict[str, str],
    created_at: str,
    argv: list[str],
) -> dict[str, Any]:
    fake_note = "FAKE ENGINE: synthetic smoke data; not benchmark evidence. " if cfg.fake else ""
    return {
        "experiment_id": cfg.experiment_id,
        "run_id": cfg.run_id,
        "created_at": created_at,
        "hypothesis": cfg.hypothesis,
        "scenario": "concurrency",
        "systems": ["S1"],
        "fake": cfg.fake,
        "dataset": {
            "audio_name": cfg.audio.name,
            "sha256": audio_sha,
            "duration_s": round(audio_duration, 3),
        },
        "variables": {
            "engine": "fake" if cfg.fake else "crispasr-cli",
            "model": cfg.model_label,
            "quant": cfg.quant,
            "threads": cfg.threads,
            "language": cfg.language,
            "levels": list(cfg.levels),
            "concurrency_max": max(cfg.levels),
            "reps": cfg.reps,
            "profile": "benchmark",
        },
        "controls": {
            "no_other_jobs": True,
            "min_free_mib": cfg.min_free_mib,
            "abort_policy": "stop the level below min-free memory or if the server dies",
            "governor_recorded": _read_governor() is not None,
        },
        "warmup": cfg.warmups_per_level,
        "reps": cfg.reps,
        "order": "level-major",
        "server_env": dict(server_env),
        "server_env_note": "VOXMANCER_DATA_DIR is a temporary directory removed after the run",
        "outputs": {
            "results": "results.jsonl",
            "fingerprint": "fingerprint.json",
            "summary": "summary.json",
        },
        "command": argv,
        "notes": fake_note + cfg.notes,
    }


def build_fingerprint(
    cfg: RunConfig,
    *,
    audio_sha: str,
    audio_duration: float,
    engine_id: str,
    engine_version: str,
    server_env: dict[str, str],
    created_at: str,
    argv: list[str],
) -> dict[str, Any]:
    return {
        "experiment_id": cfg.experiment_id,
        "run_id": cfg.run_id,
        "created_at": created_at,
        "fake": cfg.fake,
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
            "max_concurrency": max(cfg.levels),
            "note": (
                "each concurrent job is a separate CLI process with its own model copy; "
                "RAM scales with the level and no GPU is involved"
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
        },
        "variables": {
            "levels": list(cfg.levels),
            "reps": cfg.reps,
            "language": cfg.language,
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
# Server lifecycle
# --------------------------------------------------------------------------- #


class ServerHandle:
    """A disposable ``voxmancer serve`` process logging to a file."""

    def __init__(self, proc: subprocess.Popen[bytes], log_path: Path, log_file: Any) -> None:
        self.proc = proc
        self.log_path = log_path
        self._log_file = log_file

    def alive(self) -> bool:
        return self.proc.poll() is None

    def log_tail(self, lines: int = 30) -> str:
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        return "\n".join(text.strip().splitlines()[-lines:])

    def stop(self, timeout_s: float) -> None:
        try:
            if self.proc.poll() is None:
                self._signal(signal.SIGTERM)
                try:
                    self.proc.wait(timeout=timeout_s)
                except subprocess.TimeoutExpired:
                    self._signal(signal.SIGKILL)
                    self.proc.wait()
        finally:
            self._log_file.close()

    def _signal(self, signum: int) -> None:
        try:
            os.killpg(self.proc.pid, signum)
        except (ProcessLookupError, OSError):
            try:
                self.proc.send_signal(signum)
            except OSError:
                pass


def start_server(cfg: RunConfig, data_dir: Path, environment: dict[str, str]) -> ServerHandle:
    log_path = data_dir / "server.log"
    log_file = log_path.open("wb")
    cmd = [sys.executable, "-m", "voxmancer", "serve"]
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(REPO_ROOT),
            env={**os.environ, **environment},
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    except OSError as exc:
        log_file.close()
        raise SetupError(f"cannot start the server: {exc}", code="server_start_failed") from exc
    return ServerHandle(proc, log_path, log_file)


def wait_healthy(handle: ServerHandle, port: int, timeout_s: float) -> bool:
    url = f"http://127.0.0.1:{port}/health"
    deadline = time.monotonic() + timeout_s
    with httpx.Client(timeout=2.0, trust_env=False) as client:
        while time.monotonic() < deadline:
            if not handle.alive():
                return False
            try:
                response = client.get(url)
                if response.status_code == 200 and response.json().get("status") == "ok":
                    return True
            except (httpx.HTTPError, ValueError):
                pass
            time.sleep(0.2)
    return False


def _probe_engine(cfg: RunConfig) -> tuple[str, str]:
    if cfg.fake:
        return "fake", "fake"
    if cfg.binary is None or cfg.model is None:
        raise SetupError("binary and model are required to probe the engine", code="missing_engine")
    engine = CrispAsrEngine(
        binary=Path(cfg.binary),
        model_path=Path(cfg.model),
        model_id=cfg.model_label,
        threads=cfg.threads,
    )
    try:
        return engine.id, engine.version()
    except Exception:  # noqa: BLE001 - a version probe must never abort the run
        return engine.id, "unknown"


# --------------------------------------------------------------------------- #
# Async measurement
# --------------------------------------------------------------------------- #


async def _sleep_or_stop(stop: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except TimeoutError:
        pass


def _empty_sample() -> dict[str, Any]:
    return {
        "t": time.monotonic(),
        "cpu_utilization": None,
        "api_rss_bytes": None,
        "inference_rss_bytes": None,
        "memory_available_bytes": None,
        "queue_depth": None,
        "inference_in_flight": None,
        "jobs_by_status": {},
    }


def _sample_from_system(payload: dict[str, Any]) -> dict[str, Any]:
    resources = payload.get("resources") or {}
    memory = resources.get("memory") or {}
    sample = _empty_sample()
    sample.update(
        {
            "cpu_utilization": resources.get("cpu_utilization"),
            "api_rss_bytes": resources.get("process_rss_bytes"),
            "inference_rss_bytes": resources.get("inference_rss_bytes"),
            "memory_available_bytes": memory.get("available_bytes"),
            "queue_depth": payload.get("queue_depth"),
        }
    )
    return sample


async def _collect_system(
    client: httpx.AsyncClient,
    *,
    interval_s: float,
    samples: list[dict[str, Any]],
    state: BurstState,
    alive: Callable[[], bool],
    min_free_mib: float,
) -> None:
    while not state.stop.is_set():
        sample = _empty_sample()
        try:
            response = await client.get("/api/v1/system")
            response.raise_for_status()
            sample = _sample_from_system(response.json())
            metrics = await client.get("/metrics")
            if metrics.status_code == 200:
                parsed = parse_prometheus_samples(metrics.text)
                sample["inference_in_flight"] = sum_metric(parsed, "voxmancer_inference_in_flight")
                sample["jobs_by_status"] = sum_metric_by_label(
                    parsed, "voxmancer_jobs_total", "status"
                )
        except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
            sample["error"] = f"{type(exc).__name__}: {exc}"
        samples.append(sample)

        observed_free = None
        if sample.get("memory_available_bytes") is not None:
            observed_free = float(sample["memory_available_bytes"]) / (1024 * 1024)
        abort, reason = safety_verdict(observed_free, min_free_mib, alive())
        if abort and state.abort_reason is None:
            state.abort_reason = reason
        await _sleep_or_stop(state.stop, interval_s)


async def _probe_health(
    client: httpx.AsyncClient,
    *,
    interval_s: float,
    observations_ms: list[float],
    state: BurstState,
) -> None:
    while not state.stop.is_set():
        started = time.perf_counter()
        try:
            response = await client.get("/health")
            if response.status_code == 200:
                observations_ms.append((time.perf_counter() - started) * 1000.0)
        except httpx.HTTPError:
            pass
        await _sleep_or_stop(state.stop, interval_s)


async def _cancel_job(client: httpx.AsyncClient, job_id: str) -> None:
    try:
        await client.post(f"/api/v1/jobs/{job_id}/cancel")
    except httpx.HTTPError:
        pass


def _fail_record(record: dict[str, Any], code: str, reason: str | None) -> None:
    record["status"] = "failed"
    record["error_code"] = code
    record["error_reason"] = (reason or "")[:1000] or None


async def _drive_job(
    client: httpx.AsyncClient,
    cfg: RunConfig,
    record: dict[str, Any],
    *,
    audio_bytes: bytes,
    audio_seconds: float,
    state: BurstState,
    alive: Callable[[], bool],
) -> None:
    started = time.perf_counter()
    files = {"file": (cfg.audio.name, audio_bytes, "audio/wav")}
    data = {"language": cfg.language, "word_timestamps": "true"}
    try:
        response = await client.post("/api/v1/jobs", files=files, data=data)
    except httpx.HTTPError as exc:
        _fail_record(record, "client_error", f"{type(exc).__name__}: {exc}")
        return
    record["http_status"] = response.status_code
    if response.status_code != 202:
        _fail_record(record, f"http_{response.status_code}", response.text[:500])
        return
    try:
        job_id = str(response.json()["id"])
    except (ValueError, KeyError, TypeError) as exc:
        _fail_record(record, "invalid_response", f"{type(exc).__name__}: {exc}")
        return
    record["job_id"] = job_id
    record["submit_s"] = time.perf_counter() - started

    deadline = started + cfg.timeout_s
    cancelled = False
    while True:
        if not alive():
            _fail_record(record, "server_died", "the server process exited during the burst")
            return
        if state.abort_reason is not None and not cancelled:
            cancelled = True
            await _cancel_job(client, job_id)
        try:
            status_response = await client.get(f"/api/v1/jobs/{job_id}")
            status_response.raise_for_status()
            payload: dict[str, Any] | None = status_response.json()
        except (httpx.HTTPError, ValueError):
            payload = None
        if payload is not None:
            status = str(payload.get("status"))
            if status == "completed":
                record["status"] = "ok"
                duration = payload.get("audio_duration_s")
                record["audio_seconds"] = duration if duration is not None else audio_seconds
                return
            if status in {"failed", "cancelled"}:
                _fail_record(
                    record,
                    str(payload.get("error_code") or status),
                    str(payload.get("error_message") or ""),
                )
                return
        if time.perf_counter() >= deadline:
            await _cancel_job(client, job_id)
            _fail_record(
                record, "client_timeout", f"job did not finish within {cfg.timeout_s:.0f} s"
            )
            return
        await asyncio.sleep(cfg.poll_interval_s)


async def _run_job(
    client: httpx.AsyncClient,
    cfg: RunConfig,
    *,
    level: int,
    rep: int,
    index: int,
    audio_bytes: bytes,
    audio_seconds: float,
    state: BurstState,
    alive: Callable[[], bool],
) -> dict[str, Any]:
    started = time.perf_counter()
    record = make_job_record(
        experiment_id=cfg.experiment_id,
        run_id=cfg.run_id,
        level=level,
        rep=rep,
        index=index,
        fake=cfg.fake,
        audio_seconds=audio_seconds,
    )
    try:
        await _drive_job(
            client,
            cfg,
            record,
            audio_bytes=audio_bytes,
            audio_seconds=audio_seconds,
            state=state,
            alive=alive,
        )
    finally:
        record["wall_s"] = _round(time.perf_counter() - started, 4)
    return record


async def _run_burst(
    client: httpx.AsyncClient,
    cfg: RunConfig,
    *,
    level: int,
    rep: int,
    audio_bytes: bytes,
    audio_seconds: float,
    state: BurstState,
    alive: Callable[[], bool],
) -> list[dict[str, Any]]:
    tasks = [
        asyncio.create_task(
            _run_job(
                client,
                cfg,
                level=level,
                rep=rep,
                index=index,
                audio_bytes=audio_bytes,
                audio_seconds=audio_seconds,
                state=state,
                alive=alive,
            )
        )
        for index in range(level)
    ]
    return list(await asyncio.gather(*tasks))


async def measure(
    cfg: RunConfig,
    *,
    audio_bytes: bytes,
    audio_seconds: float,
    base_url: str,
    handle: ServerHandle,
    server_env: dict[str, str],
    stream: TextIO,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Warm up once, then measure every level/rep burst."""

    def alive() -> bool:
        return handle.alive()

    timeout = httpx.Timeout(60.0, connect=10.0)
    limits = httpx.Limits(max_connections=max(10, max(cfg.levels) + 4))
    records: list[dict[str, Any]] = []
    level_summaries: list[dict[str, Any]] = []

    async with (
        httpx.AsyncClient(
            base_url=base_url, timeout=timeout, limits=limits, trust_env=False
        ) as app_client,
        httpx.AsyncClient(base_url=base_url, timeout=timeout, trust_env=False) as probe_client,
    ):
        warm_state = BurstState()
        warmup = await _run_job(
            app_client,
            cfg,
            level=0,
            rep=0,
            index=0,
            audio_bytes=audio_bytes,
            audio_seconds=audio_seconds,
            state=warm_state,
            alive=alive,
        )
        if warmup["status"] != "ok":
            raise SetupError(
                f"warmup job failed ({warmup.get('error_code')}: {warmup.get('error_reason')})",
                code="warmup_failed",
            )

        unsafe_reason: str | None = None
        for level in cfg.levels:
            if unsafe_reason is not None:
                break
            for _warm in range(cfg.warmups_per_level):
                pre_abort, pre_reason = safety_verdict(free_mib(), cfg.min_free_mib, alive())
                if pre_abort:
                    unsafe_reason = pre_reason
                    break
                warm_state = BurstState()
                try:
                    await _run_burst(
                        app_client,
                        cfg,
                        level=level,
                        rep=0,
                        audio_bytes=audio_bytes,
                        audio_seconds=audio_seconds,
                        state=warm_state,
                        alive=alive,
                    )
                finally:
                    warm_state.stop.set()
                if warm_state.abort_reason is not None:
                    unsafe_reason = warm_state.abort_reason
                    break
            if unsafe_reason is not None:
                print(
                    f"[abort] level {level}: {unsafe_reason}; skipping remaining levels",
                    file=stream,
                )
                break
            for rep in range(1, cfg.reps + 1):
                pre_abort, pre_reason = safety_verdict(free_mib(), cfg.min_free_mib, alive())
                if pre_abort:
                    level_summaries.append(
                        aggregate_level(
                            level=level,
                            rep=rep,
                            records=[],
                            samples=[],
                            health_ms=[],
                            server_env=server_env,
                            min_free_mib=cfg.min_free_mib,
                            abort_reason=pre_reason,
                        )
                    )
                    unsafe_reason = pre_reason
                    print(
                        f"[abort] level {level}: {pre_reason}; skipping remaining levels",
                        file=stream,
                    )
                    break

                state = BurstState()
                samples: list[dict[str, Any]] = []
                health_observations: list[float] = []
                sampler = asyncio.create_task(
                    _collect_system(
                        probe_client,
                        interval_s=cfg.sample_interval_s,
                        samples=samples,
                        state=state,
                        alive=alive,
                        min_free_mib=cfg.min_free_mib,
                    )
                )
                prober = asyncio.create_task(
                    _probe_health(
                        probe_client,
                        interval_s=cfg.health_interval_s,
                        observations_ms=health_observations,
                        state=state,
                    )
                )
                try:
                    burst_records = await _run_burst(
                        app_client,
                        cfg,
                        level=level,
                        rep=rep,
                        audio_bytes=audio_bytes,
                        audio_seconds=audio_seconds,
                        state=state,
                        alive=alive,
                    )
                finally:
                    state.stop.set()
                    await asyncio.gather(sampler, prober, return_exceptions=True)

                records.extend(burst_records)
                summary = aggregate_level(
                    level=level,
                    rep=rep,
                    records=burst_records,
                    samples=samples,
                    health_ms=health_observations,
                    server_env=server_env,
                    min_free_mib=cfg.min_free_mib,
                    abort_reason=state.abort_reason,
                )
                level_summaries.append(summary)
                print(
                    f"[level {level}] rep {rep}/{cfg.reps}: {summary['jobs_ok']}/"
                    f"{summary['jobs']} ok, throughput="
                    f"{summary['throughput_audio_s_per_wall_s']} audio-s/s, "
                    f"p95={summary['latency_s']['p95']}s, "
                    f"health p95={summary['health_ms']['p95']}ms",
                    file=stream,
                )
                if state.abort_reason is not None:
                    unsafe_reason = state.abort_reason
                    print(
                        f"[abort] level {level}: {state.abort_reason}; skipping remaining levels",
                        file=stream,
                    )
                    break
    return records, level_summaries


# --------------------------------------------------------------------------- #
# Artifacts and runner
# --------------------------------------------------------------------------- #


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build_summary(
    cfg: RunConfig,
    *,
    levels: list[dict[str, Any]],
    records: list[dict[str, Any]],
    engine_id: str,
    engine_version: str,
    audio_sha: str,
    audio_duration: float,
    server_env: dict[str, str],
) -> dict[str, Any]:
    return {
        "experiment_id": cfg.experiment_id,
        "run_id": cfg.run_id,
        "generated_at": _utc_iso(),
        "fake": cfg.fake,
        "engine": {
            "id": engine_id,
            "version": engine_version,
            "threads": cfg.threads,
            "max_concurrency": max(cfg.levels),
            "note": (
                "each concurrent job is a separate CLI process with its own model copy; "
                "RAM scales with the level and no GPU is involved"
            ),
        },
        "audio": {
            "name": cfg.audio.name,
            "sha256": audio_sha,
            "duration_s": round(audio_duration, 3),
        },
        "levels": levels,
        "overall": summarize(cfg, levels=levels, records=records),
        "server_env": dict(server_env),
        "loadavg_end": _loadavg(),
        "notes": ("FAKE ENGINE: synthetic smoke data; not benchmark evidence. " if cfg.fake else "")
        + cfg.notes,
    }


def _write_artifacts(run_dir: Path, records: list[dict[str, Any]], summary: dict[str, Any]) -> None:
    with (run_dir / "results.jsonl").open("w", encoding="utf-8") as sink:
        for record in records:
            sink.write(json.dumps(record, ensure_ascii=False) + "\n")
    _write_json(run_dir / "summary.json", summary)


def run_harness(
    cfg: RunConfig, *, argv: list[str] | None = None, stream: TextIO | None = None
) -> int:
    """Start the server, measure every level and write artifacts."""
    out = stream or sys.stdout
    command = argv or list(sys.argv)

    if not cfg.audio.is_file():
        raise SetupError(f"audio file not found: {cfg.audio}", code="audio_missing")
    if not cfg.fake:
        if cfg.binary is None or not Path(cfg.binary).is_file():
            raise SetupError("--binary is required and must exist", code="binary_missing")
        if cfg.model is None or not Path(cfg.model).is_file():
            raise SetupError("--model is required and must exist", code="model_missing")

    run_dir = Path(cfg.out) / cfg.run_id
    if run_dir.exists() and any(run_dir.iterdir()) and not cfg.force:
        raise SetupError(
            f"run directory is not empty: {run_dir} (use --force to overwrite)",
            code="run_dir_not_empty",
        )
    run_dir.mkdir(parents=True, exist_ok=True)

    try:
        info = probe(cfg.audio)
    except Exception as exc:  # noqa: BLE001 - ffprobe failures are setup errors
        raise SetupError(
            f"cannot probe audio {cfg.audio}: {type(exc).__name__}: {exc}",
            code="audio_invalid",
        ) from exc
    audio_sha = sha256_file(cfg.audio)
    audio_seconds = info.duration_s
    audio_bytes = cfg.audio.read_bytes()
    engine_id, engine_version = _probe_engine(cfg)

    tmp_parent = Path(os.environ.get("VOXMANCER_BENCH_TMP", "/tmp"))
    data_dir = Path(tempfile.mkdtemp(prefix="voxmancer-m4-concurrency-", dir=str(tmp_parent)))
    created_at = _utc_iso()
    server_env = build_server_env(
        data_dir=data_dir,
        host="127.0.0.1",
        port=cfg.port,
        level_max=max(cfg.levels),
        fake=cfg.fake,
        fake_delay_s=cfg.fake_delay_s,
        binary=cfg.binary,
        model=cfg.model,
        threads=cfg.threads,
    )
    base_url = f"http://127.0.0.1:{cfg.port}"

    _write_json(
        run_dir / "manifest.json",
        build_manifest(
            cfg,
            audio_sha=audio_sha,
            audio_duration=audio_seconds,
            server_env=server_env,
            created_at=created_at,
            argv=command,
        ),
    )
    _write_json(
        run_dir / "fingerprint.json",
        build_fingerprint(
            cfg,
            audio_sha=audio_sha,
            audio_duration=audio_seconds,
            engine_id=engine_id,
            engine_version=engine_version,
            server_env=server_env,
            created_at=created_at,
            argv=command,
        ),
    )

    try:
        handle = start_server(cfg, data_dir, server_env)
        try:
            if not wait_healthy(handle, cfg.port, cfg.startup_timeout_s):
                raise SetupError(
                    "the server did not become healthy; log tail:\n" + handle.log_tail(),
                    code="server_unhealthy",
                )
            records, levels = asyncio.run(
                measure(
                    cfg,
                    audio_bytes=audio_bytes,
                    audio_seconds=audio_seconds,
                    base_url=base_url,
                    handle=handle,
                    server_env=server_env,
                    stream=out,
                )
            )
            summary = build_summary(
                cfg,
                levels=levels,
                records=records,
                engine_id=engine_id,
                engine_version=engine_version,
                audio_sha=audio_sha,
                audio_duration=audio_seconds,
                server_env=server_env,
            )
        finally:
            handle.stop(cfg.shutdown_timeout_s)
    finally:
        shutil.rmtree(data_dir, ignore_errors=True)

    _write_artifacts(run_dir, records, summary)
    fingerprint_path = run_dir / "fingerprint.json"
    try:
        fingerprint = json.loads(fingerprint_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        fingerprint = {}
    if isinstance(fingerprint, dict):
        fingerprint["loadavg_end"] = summary["loadavg_end"]
        _write_json(fingerprint_path, fingerprint)

    overall = summary["overall"]
    print(
        f"done: {overall['jobs_ok']}/{overall['jobs']} jobs ok, "
        f"{overall['errors']} failed, levels={overall['levels_measured']}, "
        f"aborted={overall['levels_aborted']}, saturation="
        f"{overall['saturation']['level']} -> {run_dir}",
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


def _levels_type(raw: str) -> list[int]:
    try:
        return parse_levels(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Reproducible M4 concurrency harness")
    parser.add_argument("--binary", type=Path, default=None, help="path to the crispasr binary")
    parser.add_argument("--model", type=Path, default=None, help="path to the GGUF model")
    parser.add_argument(
        "--model-label",
        default="nano",
        help="descriptive label in artifacts; the model is VOXMANCER_CRISPASR_MODEL",
    )
    parser.add_argument("--quant", default="q4_k")
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--language", default="es")
    parser.add_argument("--levels", type=_levels_type, default=parse_levels("1,2,4"))
    parser.add_argument("--reps", type=_positive_int, default=5)
    parser.add_argument("--warmups-per-level", type=_non_negative_int, default=1)
    parser.add_argument("--threads", type=_positive_int, default=4)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_ROOT / "M4-E06")
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--experiment-id", default="M4-E06")
    parser.add_argument("--hypothesis", default="H5")
    parser.add_argument("--fake", action="store_true", help="run the deterministic fake engine")
    parser.add_argument("--fake-delay-s", type=float, default=0.0)
    parser.add_argument("--port", type=_positive_int, default=8097)
    parser.add_argument("--timeout-s", type=_positive_float, default=3600.0)
    parser.add_argument("--min-free-mib", type=_positive_float, default=1024.0)
    parser.add_argument("--startup-timeout-s", type=_positive_float, default=60.0)
    parser.add_argument("--poll-interval-s", type=_positive_float, default=0.2)
    parser.add_argument("--sample-interval-s", type=_positive_float, default=0.5)
    parser.add_argument("--health-interval-s", type=_positive_float, default=0.2)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--notes", default="")
    return parser.parse_args(argv)


def _config_from_args(args: argparse.Namespace) -> RunConfig:
    if args.port > 65535:
        raise SetupError("--port must be <= 65535", code="invalid_port")
    run_id = args.run_id or default_run_id()
    if "/" in run_id or "\\" in run_id or run_id in {".", ".."}:
        raise SetupError("--run-id must be a single directory name", code="invalid_run_id")
    return RunConfig(
        audio=args.audio,
        levels=args.levels,
        reps=args.reps,
        warmups_per_level=args.warmups_per_level,
        threads=args.threads,
        out=args.out,
        run_id=run_id,
        binary=args.binary,
        model=args.model,
        model_label=args.model_label,
        quant=args.quant,
        language=args.language,
        experiment_id=args.experiment_id,
        hypothesis=args.hypothesis,
        fake=args.fake,
        port=args.port,
        timeout_s=args.timeout_s,
        min_free_mib=args.min_free_mib,
        poll_interval_s=args.poll_interval_s,
        sample_interval_s=args.sample_interval_s,
        health_interval_s=args.health_interval_s,
        fake_delay_s=args.fake_delay_s,
        startup_timeout_s=args.startup_timeout_s,
        force=args.force,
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
