#!/usr/bin/env python3
"""Reproducible multi-clip benchmark runner for M4 (protocol v0.2).

Runs a full clip manifest through the CrispASR CLI adapter, one measured run at
a time, and writes machine-readable artifacts under
``benchmarks/m4/<experiment_id>/<run_id>/``:

- ``manifest.json``      experiment description (written before measuring)
- ``fingerprint.json``   host/engine/model/dataset/runtime fingerprint
- ``results.jsonl``      one line per measured rep (failures included)
- ``summary.json``       per-system aggregates, bootstrap CIs and per-clip audit

The runner reuses the M1 single-clip harness helpers in ``run.py`` (CPU model,
RAM, percentile) and the scorer in ``scoring.py`` (same normalizer, WER/CER and
edit distance), so both tools agree on what normalization means.

Honesty rules enforced here:

- ``process_time_s`` is the engine-reported inference time
  (``engine.last_engine_seconds``) when present, because it excludes per-call
  model load. Wall time is always recorded separately. When the engine reports
  no timing, wall time is used and the record says so in ``notes``.
- Every measured CLI call is a fresh process, so ``run_kind`` is ``cold`` for
  every measured rep: the model is reloaded each time and no persistent warm
  state exists. The record notes say so; ``warm`` is not claimed.
- The audio SHA-256 is verified against the manifest before every run. A
  mismatch or missing file is recorded as a failure and the next clip runs.
- The GPU section comes from ``detect_gpu_provider(...).snapshot()`` and never
  invents availability.

Exit codes: ``0`` when the manifest finished (even with recorded failures; the
count is printed), ``2`` for setup errors (bad manifest, refusing to overwrite).

Usage::

    python tools/bench/m4.py \\
      --manifest docs/benchmarks/m4/dataset_manifest.jsonl \\
      --audio-root /tmp/opencode/voxmancer-m4/dataset \\
      --binary /path/crispasr --model /path/nano-q8_0.gguf \\
      --experiment-id M4-E02 --system S1 --model-label nano --quant q8_0 \\
      --threads 4 --language es --warmups 3 --reps 5 \\
      --bootstrap 1000 --seed 20261210 \\
      --out benchmarks/m4/M4-E02

No network access is performed. Audio is never copied into the repository.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import random
import resource
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from threading import Event
from typing import Any, TextIO

BENCH_DIR = Path(__file__).resolve().parent
REPO_ROOT = BENCH_DIR.parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(BENCH_DIR))

from procmon import MEMORY_FLOOR_MIB, MemoryGuard, ProcessTreeSampler  # noqa: E402
from run import cpu_model, mem_total_gib, percentile  # noqa: E402
from scoring import cer as score_cer  # noqa: E402
from scoring import edit_distance, normalize  # noqa: E402
from scoring import wer as score_wer  # noqa: E402
from term_recall import clip_recall  # noqa: E402

from voxmancer.audio.probe import sha256_file  # noqa: E402
from voxmancer.engines.crispasr import CrispAsrEngine  # noqa: E402
from voxmancer.gpu import (  # noqa: E402
    GpuSnapshot,
    GpuUnavailable,
    detect_gpu_provider,
)
from voxmancer.models import TranscriptionRequest, TranscriptionResult, VoxmancerError  # noqa: E402

REQUIRED_FIELDS = ("clip_id", "audio_path", "audio_sha256", "duration_s")
CI_LEVEL = 0.95
DEFAULT_OUT_ROOT = REPO_ROOT / "benchmarks" / "m4"


class BenchmarkError(Exception):
    """A setup or clip-level problem with a stable machine code."""

    def __init__(self, message: str, *, code: str = "benchmark_error") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass
class RunConfig:
    manifest: Path
    audio_root: Path
    binary: Path | None = None
    model: Path | None = None
    experiment_id: str = "M4-EXPERIMENT"
    system: str = "S1"
    model_label: str = "nano"
    quant: str = "q8_0"
    threads: int = 4
    language: str = "es"
    warmups: int = 3
    reps: int = 5
    bootstrap: int = 1000
    seed: int = 20261210
    timeout_s: float = 3600.0
    out: Path | None = None
    limit: int | None = None
    resume: bool = False
    force: bool = False
    dry_run: bool = False
    hypothesis: str | None = None
    notes: str = ""
    transcript_mode: str = "verbatim"
    run_id: str | None = None
    compare: Path | None = None
    engine: str = "crispasr"
    dtype: str = "float32"
    min_free_mib: float = MEMORY_FLOOR_MIB
    rss_interval_s: float = 0.05
    ni_wer_margin_pp: float = 0.5
    ni_term_margin_pp: float = 2.0
    cold_probe: bool = True


@dataclass(frozen=True)
class ScoreSample:
    """Per-clip error counts used by the micro scorer and the bootstrap."""

    clip_id: str
    errors: int
    ref_tokens: int
    char_errors: int
    ref_chars: int
    term_missed: int = 0
    term_expected: int = 0


# --------------------------------------------------------------------------- #
# Manifest and audio verification
# --------------------------------------------------------------------------- #


def load_manifest(path: Path) -> list[dict[str, Any]]:
    """Load and validate a JSONL clip manifest; ids must be unique."""
    if not path.is_file():
        raise BenchmarkError(f"manifest not found: {path}", code="manifest_not_found")
    clips: list[dict[str, Any]] = []
    seen: set[str] = set()
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise BenchmarkError(
                f"manifest line {lineno} is not valid JSON: {exc.msg}",
                code="manifest_invalid_json",
            ) from exc
        if not isinstance(row, dict):
            raise BenchmarkError(
                f"manifest line {lineno} is not a JSON object", code="manifest_invalid_row"
            )
        missing = [field for field in REQUIRED_FIELDS if row.get(field) in (None, "")]
        if not (row.get("reference") or row.get("reference_raw")):
            missing.append("reference")
        if missing:
            raise BenchmarkError(
                f"manifest line {lineno} is missing fields: {', '.join(missing)}",
                code="manifest_missing_field",
            )
        try:
            duration = float(row["duration_s"])
        except (TypeError, ValueError) as exc:
            raise BenchmarkError(
                f"manifest line {lineno} has a non-numeric duration_s",
                code="manifest_invalid_duration",
            ) from exc
        if duration <= 0:
            raise BenchmarkError(
                f"manifest line {lineno} has a non-positive duration_s",
                code="manifest_invalid_duration",
            )
        clip_id = str(row["clip_id"])
        if clip_id in seen:
            raise BenchmarkError(
                f"duplicate clip_id in manifest: {clip_id}", code="manifest_duplicate_clip"
            )
        seen.add(clip_id)
        row["clip_id"] = clip_id
        clips.append(row)
    if not clips:
        raise BenchmarkError("manifest is empty", code="manifest_empty")
    return clips


def clip_audio_path(clip: dict[str, Any], audio_root: Path) -> Path:
    relative = Path(str(clip["audio_path"]))
    return relative if relative.is_absolute() else audio_root / relative


def verify_clip_audio(clip: dict[str, Any], audio_root: Path) -> tuple[Path, str]:
    """Resolve the clip and verify its SHA-256 against the manifest."""
    path = clip_audio_path(clip, audio_root)
    if not path.is_file():
        raise BenchmarkError(f"audio file missing: {path}", code="audio_missing")
    actual = sha256_file(path)
    expected = str(clip["audio_sha256"]).lower()
    if actual != expected:
        raise BenchmarkError(
            f"audio checksum mismatch for {clip['clip_id']}: "
            f"expected {expected[:12]}..., got {actual[:12]}...",
            code="audio_sha256_mismatch",
        )
    return path, actual


# --------------------------------------------------------------------------- #
# Host fingerprint helpers
# --------------------------------------------------------------------------- #


def _safe_sha256(path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        return sha256_file(Path(path))
    except OSError:
        return None


def _safe_version(engine: Any) -> str:
    try:
        return str(engine.version())
    except Exception:  # noqa: BLE001 - probe must never abort the benchmark
        return "unknown"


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
            [tool, "-version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = (completed.stdout or completed.stderr).strip().splitlines()
    return lines[0] if lines else None


def gpu_fingerprint() -> list[dict[str, Any]]:
    """Return the honest GPU state from the null provider (never invented)."""
    snapshot = detect_gpu_provider().snapshot()
    payload = asdict(snapshot)
    payload["available"] = isinstance(snapshot, GpuSnapshot)
    if isinstance(snapshot, GpuUnavailable):
        payload["reason"] = snapshot.reason
    else:
        payload["reason"] = None
    return [payload]


def child_peak_rss_crosscheck_bytes() -> int:
    """Legacy cumulative max RSS of any reaped child, bytes (Linux KiB).

    Kept only as a cross-check. It is NOT a per-run measurement: it is a
    high-water mark across every child the benchmark process ever reaped, so it
    must never be attached to an individual run. M4-R02 replaced its use.
    """
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return int(usage.ru_maxrss) * 1024


def _round(value: float | None, digits: int = 4) -> float | None:
    return None if value is None else round(value, digits)


def _now(now: datetime | None = None) -> datetime:
    return now or datetime.now(UTC)


def utc_run_id(now: datetime | None = None) -> str:
    return _now(now).strftime("%Y-%m-%dT%H-%M-%SZ")


def _utc_iso(now: datetime | None = None) -> str:
    return _now(now).isoformat()


def _dataset_license(clips: list[dict[str, Any]]) -> str | None:
    licenses = sorted({str(c["license"]) for c in clips if c.get("license")})
    return " / ".join(licenses) if licenses else None


def build_fingerprint(
    cfg: RunConfig,
    engine: Any,
    *,
    manifest_sha256: str,
    clips: list[dict[str, Any]],
    run_id: str,
    argv: list[str],
    created_at: str | None = None,
) -> dict[str, Any]:
    """Assemble the environment fingerprint without inventing unavailable values."""
    return {
        "experiment_id": cfg.experiment_id,
        "run_id": run_id,
        "created_at": created_at or _utc_iso(),
        "host": {
            "cpu": cpu_model(),
            "ram_gib": mem_total_gib(),
            "kernel": platform.release(),
            "os": platform.platform(),
            "python": platform.python_version(),
        },
        "loadavg_start": _loadavg(),
        "engine": {
            "id": getattr(engine, "id", "unknown"),
            "version": _safe_version(engine),
            "binary_sha256": _safe_sha256(getattr(engine, "binary", None)),
            "threads": cfg.threads,
            "process_mode": getattr(engine, "process_mode", "subprocess"),
            "load_seconds": getattr(engine, "last_load_seconds", None),
            "model_format": getattr(engine, "model_format", None),
            "flags": {
                "language": cfg.language,
                "transcript_mode": cfg.transcript_mode,
                "timeout_s": cfg.timeout_s,
                "dtype": cfg.dtype,
            },
        },
        "model": {
            "label": cfg.model_label,
            "path_name": Path(cfg.model).name if cfg.model is not None else None,
            "sha256": _safe_sha256(cfg.model),
            "quant": cfg.quant,
        },
        "dataset": {
            "manifest_name": cfg.manifest.name,
            "manifest_sha256": manifest_sha256,
            "clips": len(clips),
            "license": _dataset_license(clips),
        },
        "runtime": {
            "python": platform.python_version(),
            "ffmpeg": _tool_version("ffmpeg"),
            "ffprobe": _tool_version("ffprobe"),
            "omp_threads": os.environ.get("OMP_NUM_THREADS"),
        },
        "governor": _read_governor(),
        "gpu": gpu_fingerprint(),
        "command": argv,
    }


def build_experiment_manifest(
    cfg: RunConfig,
    *,
    manifest_sha256: str,
    clips: list[dict[str, Any]],
    run_id: str,
    created_at: str,
    argv: list[str],
) -> dict[str, Any]:
    return {
        "experiment_id": cfg.experiment_id,
        "run_id": run_id,
        "created_at": created_at,
        "hypothesis": cfg.hypothesis,
        "systems": [cfg.system],
        "dataset": {
            "manifest_name": cfg.manifest.name,
            "sha256": manifest_sha256,
            "clips": len(clips),
            "license": _dataset_license(clips),
            "audio_seconds": round(sum(float(c["duration_s"]) for c in clips), 3),
        },
        "variables": {
            "engine": cfg.engine,
            "model": cfg.model_label,
            "quant": cfg.quant,
            "dtype": cfg.dtype,
            "threads": cfg.threads,
            "language": cfg.language,
            "concurrency": 1,
            "profile": "benchmark",
            "transcript_mode": cfg.transcript_mode,
        },
        "controls": {
            "no_other_jobs": True,
            "governor_recorded": _read_governor() is not None,
            "loadavg_max": None,
            "min_free_mib": cfg.min_free_mib,
            "rss_sampling_interval_s": cfg.rss_interval_s,
            "rss_method": "per-run-process-tree-sampler",
            "page_cache_controlled": False,
        },
        "seed": cfg.seed,
        "bootstrap": {"resamples": cfg.bootstrap, "ci": CI_LEVEL, "paired_by": "clip"},
        "non_inferiority": {
            "wer_margin_pp": cfg.ni_wer_margin_pp,
            "term_miss_margin_pp": cfg.ni_term_margin_pp,
        },
        "warmup": cfg.warmups,
        "reps": cfg.reps,
        "run_kind": ["cold_uncontrolled_probe", "warm_page_cache_uncontrolled"],
        "cold_probe": cfg.cold_probe,
        "order": "clip-major",
        "outputs": {
            "results": "results.jsonl",
            "fingerprint": "fingerprint.json",
            "summary": "summary.json",
        },
        "command": argv,
        "notes": cfg.notes,
    }


# --------------------------------------------------------------------------- #
# Scoring and bootstrap
# --------------------------------------------------------------------------- #


def score_clip(
    clip_id: str,
    reference: str,
    hypothesis: str,
    terms: list[str] | None = None,
) -> ScoreSample:
    """Per-clip error counts using the shared benchmark normalizer."""
    ref_tokens = normalize(reference).split()
    hyp_tokens = normalize(hypothesis).split()
    ref_chars = normalize(reference).replace(" ", "")
    hyp_chars = normalize(hypothesis).replace(" ", "")
    errors = edit_distance(ref_tokens, hyp_tokens) if ref_tokens else 0
    char_errors = edit_distance(ref_chars, hyp_chars) if ref_chars else 0
    present, expected, _, _ = clip_recall(terms or [], hypothesis)
    return ScoreSample(
        clip_id=clip_id,
        errors=errors,
        ref_tokens=len(ref_tokens),
        char_errors=char_errors,
        ref_chars=len(ref_chars),
        term_missed=max(0, expected - present),
        term_expected=expected,
    )


def score_samples(records: list[dict[str, Any]]) -> list[ScoreSample]:
    """One sample per clip, from that clip's first successful run."""
    first_ok: dict[str, dict[str, Any]] = {}
    for record in records:
        if record.get("status") != "ok":
            continue
        clip_id = str(record["clip_id"])
        first_ok.setdefault(clip_id, record)
    return [
        score_clip(
            clip_id,
            record.get("reference") or "",
            record.get("text") or "",
            record.get("terms") or [],
        )
        for clip_id, record in sorted(first_ok.items())
    ]


def _micro(samples: list[ScoreSample], errors_attr: str, units_attr: str) -> float | None:
    errors = sum(getattr(s, errors_attr) for s in samples)
    units = sum(getattr(s, units_attr) for s in samples)
    return errors / units if units else None


def _ratio_for_indexes(indexes: list[int], errors: list[int], units: list[int]) -> float | None:
    total_errors = sum(errors[i] for i in indexes)
    total_units = sum(units[i] for i in indexes)
    return total_errors / total_units if total_units else None


def bootstrap_ci(
    samples: list[ScoreSample],
    *,
    resamples: int,
    rng: random.Random,
    errors_attr: str = "errors",
    units_attr: str = "ref_tokens",
) -> dict[str, Any]:
    """Clip-level bootstrap of a micro ratio (errors / units)."""
    if not samples or resamples <= 0:
        return {
            "point": _round(_micro(samples, errors_attr, units_attr), 4),
            "mean": None,
            "ci_low": None,
            "ci_high": None,
            "resamples": resamples,
            "ci_level": CI_LEVEL,
        }
    errors = [getattr(s, errors_attr) for s in samples]
    units = [getattr(s, units_attr) for s in samples]
    count = len(samples)
    values: list[float] = []
    for _ in range(resamples):
        indexes = [rng.randrange(count) for _ in range(count)]
        value = _ratio_for_indexes(indexes, errors, units)
        if value is not None:
            values.append(value)
    values.sort()
    return {
        "point": _round(_micro(samples, errors_attr, units_attr), 4),
        "mean": _round(sum(values) / len(values), 4) if values else None,
        "ci_low": _round(percentile(values, (1 - CI_LEVEL) / 2), 4),
        "ci_high": _round(percentile(values, 1 - (1 - CI_LEVEL) / 2), 4),
        "resamples": resamples,
        "ci_level": CI_LEVEL,
    }


def _sample_errors_units(sample: ScoreSample, errors_attr: str, units_attr: str) -> tuple[int, int]:
    """Return (errors, units) for the requested metric of one sample."""
    if errors_attr == "errors":
        return sample.errors, sample.ref_tokens
    if errors_attr == "char_errors":
        return sample.char_errors, sample.ref_chars
    if errors_attr == "term_missed":
        return sample.term_missed, sample.term_expected
    return int(getattr(sample, errors_attr)), int(getattr(sample, units_attr))


def paired_bootstrap(
    samples_a: list[ScoreSample],
    samples_b: list[ScoreSample],
    *,
    resamples: int,
    rng: random.Random,
    errors_attr: str = "errors",
    units_attr: str = "ref_tokens",
) -> dict[str, Any]:
    """Paired (clip-matched) bootstrap of the difference A - B.

    A positive difference means A has the higher error rate (worse). If the CI
    includes zero, no difference is claimed. This is a difference test; it does
    not by itself prove equivalence (see ``non_inferiority``).
    """
    by_clip_b = {s.clip_id: s for s in samples_b}
    pairs = [(s, by_clip_b[s.clip_id]) for s in samples_a if s.clip_id in by_clip_b]
    all_clip_ids = {s.clip_id for s in samples_a} | {s.clip_id for s in samples_b}
    metric = {
        "errors": "wer",
        "char_errors": "cer",
        "term_missed": "term_miss_rate",
    }.get(errors_attr, errors_attr)
    result: dict[str, Any] = {
        "paired_clips": len(pairs),
        "unpaired_clips": len(all_clip_ids) - len(pairs),
        "resamples": resamples,
        "ci_level": CI_LEVEL,
        "difference": "A_minus_B",
        "error_metric": metric,
    }
    if len(pairs) < 2 or resamples <= 0:
        result.update({"point": None, "mean": None, "ci_low": None, "ci_high": None})
        result["conclusion"] = "sin diferencia demostrable"
        return result
    values_a = [_sample_errors_units(p[0], errors_attr, units_attr) for p in pairs]
    values_b = [_sample_errors_units(p[1], errors_attr, units_attr) for p in pairs]
    errors_a = [v[0] for v in values_a]
    units_a = [v[1] for v in values_a]
    errors_b = [v[0] for v in values_b]
    units_b = [v[1] for v in values_b]
    count = len(pairs)
    differences: list[float] = []
    for _ in range(resamples):
        indexes = [rng.randrange(count) for _ in range(count)]
        ratio_a = _ratio_for_indexes(indexes, errors_a, units_a)
        ratio_b = _ratio_for_indexes(indexes, errors_b, units_b)
        if ratio_a is not None and ratio_b is not None:
            differences.append(ratio_a - ratio_b)
    differences.sort()
    point_a = sum(errors_a) / sum(units_a) if sum(units_a) else None
    point_b = sum(errors_b) / sum(units_b) if sum(units_b) else None
    point = None if point_a is None or point_b is None else point_a - point_b
    low = percentile(differences, (1 - CI_LEVEL) / 2)
    high = percentile(differences, 1 - (1 - CI_LEVEL) / 2)
    result.update(
        {
            "point": _round(point, 4),
            "mean": _round(sum(differences) / len(differences), 4) if differences else None,
            "ci_low": _round(low, 4),
            "ci_high": _round(high, 4),
        }
    )
    if low is None or high is None or low <= 0 <= high:
        result["conclusion"] = "sin diferencia demostrable"
    else:
        result["conclusion"] = (
            "A tiene mayor tasa de error" if low > 0 else "B tiene mayor tasa de error"
        )
    return result


def non_inferiority(
    comparison: dict[str, Any],
    *,
    margin_pp: float,
    metric: str,
) -> dict[str, Any]:
    """Judge a paired difference A - B against a pre-declared margin.

    ``margin_pp`` is in percentage points (0.5 pp -> 0.005). Higher differences
    mean A is worse (WER, missed terms). The rule is deliberately conservative:

    - ``non_inferior`` only when the whole 95 % paired CI lies below the margin.
    - ``inferior`` only when the whole CI lies above the margin.
    - ``inconclusive`` otherwise (including a CI that straddles the margin).

    A non-significant difference test is NOT equivalence; this function is the
    one that decides non-inferiority.
    """
    margin = margin_pp / 100.0
    low = comparison.get("ci_low")
    high = comparison.get("ci_high")
    point = comparison.get("point")
    payload: dict[str, Any] = {
        "metric": metric,
        "margin_pp": margin_pp,
        "margin_absolute": margin,
        "difference": "A_minus_B",
        "ci_low": low,
        "ci_high": high,
        "point": point,
        "ci_level": CI_LEVEL,
        "paired_clips": comparison.get("paired_clips"),
    }
    if low is None or high is None:
        payload["conclusion"] = "inconclusive"
        payload["reason"] = "no paired CI available"
        return payload
    if high < margin:
        payload["conclusion"] = "non_inferior"
        payload["reason"] = "the whole CI is below the non-inferiority margin"
    elif low > margin:
        payload["conclusion"] = "inferior"
        payload["reason"] = "the whole CI is above the non-inferiority margin"
    else:
        payload["conclusion"] = "inconclusive"
        payload["reason"] = "the CI straddles the non-inferiority margin"
    return payload


# --------------------------------------------------------------------------- #
# Measurement
# --------------------------------------------------------------------------- #


def _base_record(
    cfg: RunConfig,
    *,
    run_id: str,
    engine_meta: dict[str, Any],
    clip: dict[str, Any],
    rep: int,
    audio_sha256: str | None,
    run_kind: str = "warm_page_cache_uncontrolled",
    page_cache_state: str = "warm_uncontrolled",
) -> dict[str, Any]:
    process_mode = str(engine_meta.get("process_mode") or "subprocess")
    return {
        "experiment_id": cfg.experiment_id,
        "run_id": run_id,
        "system": cfg.system,
        "clip_id": clip["clip_id"],
        "rep": rep,
        "run_kind": run_kind,
        "process_kind": ("fresh_process" if process_mode == "subprocess" else "resident_process"),
        "model_resident": process_mode == "in_process",
        "page_cache_controlled": False,
        "page_cache_state": page_cache_state,
        "seed": cfg.seed,
        "engine": engine_meta["id"],
        "engine_version": engine_meta["version"],
        "model": cfg.model_label,
        "quant": cfg.quant,
        "threads": cfg.threads,
        "profile": "benchmark",
        "concurrent_jobs": 1,
        "audio_sha256": audio_sha256,
        "audio_duration_s": None,
        "process_time_s": None,
        "wall_time_s": None,
        "load_time_s": engine_meta.get("load_seconds"),
        "load_time_reason": (
            None
            if engine_meta.get("load_seconds") is not None
            else "cli reloads weights per job; not separable without a persistent engine"
        ),
        "cold_start_s": None,
        "startup_overhead_s": None,
        "phase_s": {
            "preprocessing": None,
            "model_load": engine_meta.get("load_seconds"),
            "inference": None,
            "postprocessing": None,
        },
        "rtf": None,
        "rtfx": None,
        "ttfs_s": None,
        "peak_rss_bytes": None,
        "peak_pss_bytes": None,
        "root_peak_hwm_bytes": None,
        "baseline_rss_bytes": None,
        "peak_inference_rss_bytes": None,
        "min_mem_available_bytes": None,
        "rss_sampling": None,
        "memory_guard": None,
        "child_peak_rss_crosscheck_bytes": None,
        "energy_j": None,
        "text": None,
        "reference": clip.get("reference") or clip.get("reference_raw") or "",
        "terms": list(clip.get("terms") or []),
        "wer": None,
        "cer": None,
        "term_recall": None,
        "word_timestamps": None,
        "status": "failed",
        "error_code": None,
        "error_reason": None,
        "notes": "",
    }


def _measure(
    engine: Any,
    cfg: RunConfig,
    *,
    run_id: str,
    engine_meta: dict[str, Any],
    clip: dict[str, Any],
    audio_path: Path,
    audio_sha256: str,
    rep: int,
    cancel_event: Event,
    run_kind: str = "warm_page_cache_uncontrolled",
    page_cache_state: str = "warm_uncontrolled",
) -> dict[str, Any]:
    record = _base_record(
        cfg,
        run_id=run_id,
        engine_meta=engine_meta,
        clip=clip,
        rep=rep,
        audio_sha256=audio_sha256,
        run_kind=run_kind,
        page_cache_state=page_cache_state,
    )
    request = TranscriptionRequest(
        audio_path=audio_path,
        model=cfg.model_label,
        language=None if cfg.language == "auto" else cfg.language,
        transcript_mode=cfg.transcript_mode,
        word_timestamps=True,
    )
    sampler = ProcessTreeSampler(interval_s=cfg.rss_interval_s)
    guard = MemoryGuard(floor_mib=cfg.min_free_mib, cancel_event=cancel_event)
    in_process = getattr(engine, "process_mode", "subprocess") == "in_process"
    if in_process:
        sampler.start()
    elif hasattr(engine, "on_child_start"):
        # Started by the adapter as soon as the child process exists.
        engine.on_child_start = sampler.start_for_pid
    started = time.perf_counter()
    guard.start()
    try:
        result: TranscriptionResult = engine.transcribe_controlled(
            request, cancel_event=cancel_event, timeout_s=cfg.timeout_s
        )
    except VoxmancerError as exc:
        sampling = sampler.stop()
        guard_state = guard.stop()
        code = "memory_floor" if guard.tripped else exc.code
        record.update(
            status="aborted" if guard.tripped else "failed",
            error_code=code,
            error_reason=exc.message,
            wall_time_s=round(time.perf_counter() - started, 3),
            rss_sampling=sampling.as_dict(),
            memory_guard=guard_state,
        )
        return record
    except Exception as exc:  # noqa: BLE001 - B-05: one clip must not abort the manifest
        sampling = sampler.stop()
        guard_state = guard.stop()
        record.update(
            status="failed",
            error_code="unexpected_error",
            error_reason=f"{type(exc).__name__}: {exc}",
            wall_time_s=round(time.perf_counter() - started, 3),
            rss_sampling=sampling.as_dict(),
            memory_guard=guard_state,
        )
        return record

    sampling = sampler.stop()
    guard_state = guard.stop()
    engine_s = getattr(engine, "last_engine_seconds", None)
    wall_s = getattr(engine, "last_wall_seconds", None) or (time.perf_counter() - started)
    effective_s = engine_s if engine_s is not None else wall_s
    duration_s = result.duration_s or float(clip["duration_s"])
    load_s = getattr(engine, "last_load_seconds", None)
    overhead_s = max(0.0, wall_s - effective_s)
    notes = (
        "fresh process after warm-ups; OS page cache is warm but uncontrolled "
        "(cache dropping is not authorized); model weights are reloaded per job; "
        "peak_rss_bytes is measured per run by process-tree sampling, not RUSAGE_CHILDREN"
    )
    if in_process:
        notes = (
            "resident in-process model after a single load; page cache uncontrolled; "
            "peak_rss_bytes samples the benchmark process tree and includes the runtime"
        )
    if engine_s is None:
        notes += "; engine reported no inference timing, process_time_s is wall time"
    record.update(
        status="ok",
        audio_duration_s=round(duration_s, 3),
        process_time_s=round(effective_s, 3),
        wall_time_s=round(wall_s, 3),
        cold_start_s=round(wall_s, 3) if run_kind.startswith("cold") else None,
        startup_overhead_s=round(overhead_s, 3),
        load_time_s=load_s,
        phase_s={
            "preprocessing": None,
            "model_load": round(load_s, 3) if load_s is not None else None,
            "inference": round(engine_s, 3) if engine_s is not None else None,
            "postprocessing": None,
        },
        rtf=round(effective_s / duration_s, 4),
        rtfx=round(duration_s / effective_s, 2),
        peak_rss_bytes=sampling.peak_rss_bytes,
        peak_pss_bytes=sampling.peak_pss_bytes,
        root_peak_hwm_bytes=sampling.root_peak_hwm_bytes,
        baseline_rss_bytes=sampling.baseline_rss_bytes,
        peak_inference_rss_bytes=sampling.peak_inference_rss_bytes,
        min_mem_available_bytes=guard_state.get("min_available_bytes"),
        rss_sampling=sampling.as_dict(),
        memory_guard=guard_state,
        child_peak_rss_crosscheck_bytes=child_peak_rss_crosscheck_bytes(),
        text=result.text,
        wer=None,
        cer=None,
        word_timestamps={
            "supported": result.word_timestamps.supported,
            "resolution_ms": result.word_timestamps.resolution_ms,
            "source": result.word_timestamps.source,
        },
        error_code=None,
        error_reason=None,
        notes=notes,
    )
    reference = record["reference"]
    if reference:
        record["wer"] = score_wer(reference, result.text)
        record["cer"] = score_cer(reference, result.text)
    present, expected, _, _ = clip_recall(record["terms"], result.text)
    record["term_recall"] = round(present / expected, 4) if expected else None
    return record


def completed_pairs(results_path: Path, system: str) -> set[tuple[str, int]]:
    """Pairs (clip_id, rep) already present in an existing results file."""
    pairs: set[tuple[str, int]] = set()
    if not results_path.is_file():
        return pairs
    for line in results_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(record, dict) or record.get("system") != system:
            continue
        clip_id = record.get("clip_id")
        rep = record.get("rep")
        if isinstance(clip_id, str) and isinstance(rep, int):
            pairs.add((clip_id, rep))
    return pairs


# --------------------------------------------------------------------------- #
# Summary
# --------------------------------------------------------------------------- #


def summarize(
    cfg: RunConfig,
    *,
    run_id: str,
    records: list[dict[str, Any]],
    loadavg_end: list[float] | None,
) -> dict[str, Any]:
    ok = [r for r in records if r.get("status") == "ok"]
    failed = [r for r in records if r.get("status") != "ok"]
    samples = score_samples(records)
    bootstrap_rng = random.Random(cfg.seed)
    wer_ci = bootstrap_ci(samples, resamples=cfg.bootstrap, rng=bootstrap_rng)
    cer_ci = bootstrap_ci(
        samples,
        resamples=cfg.bootstrap,
        rng=bootstrap_rng,
        errors_attr="char_errors",
        units_attr="ref_chars",
    )
    term_ci = bootstrap_ci(
        samples,
        resamples=cfg.bootstrap,
        rng=bootstrap_rng,
        errors_attr="term_missed",
        units_attr="term_expected",
    )
    wall_values = [r["wall_time_s"] for r in ok if r.get("wall_time_s") is not None]
    process_values = [r["process_time_s"] for r in ok if r.get("process_time_s") is not None]
    rss_values = [r["peak_rss_bytes"] for r in ok if r.get("peak_rss_bytes") is not None]
    pss_values = [r["peak_pss_bytes"] for r in ok if r.get("peak_pss_bytes") is not None]
    memory_min_values = [
        r["min_mem_available_bytes"] for r in ok if r.get("min_mem_available_bytes") is not None
    ]
    audio_seconds = sum(r["audio_duration_s"] or 0.0 for r in ok)
    engine_seconds = sum(r["process_time_s"] or 0.0 for r in ok)
    wall_seconds = sum(wall_values)
    all_run_samples = [
        score_clip(
            str(r["clip_id"]),
            r.get("reference") or "",
            r.get("text") or "",
            r.get("terms") or [],
        )
        for r in ok
    ]
    failure_codes: dict[str, int] = {}
    for record in failed:
        code = str(record.get("error_code") or "unknown")
        failure_codes[code] = failure_codes.get(code, 0) + 1

    per_clip: list[dict[str, Any]] = []
    for clip_id in sorted({str(r["clip_id"]) for r in records}):
        clip_records = [r for r in records if str(r["clip_id"]) == clip_id]
        clip_ok = [r for r in clip_records if r.get("status") == "ok"]
        first_ok = clip_ok[0] if clip_ok else None
        clip_audio = first_ok["audio_duration_s"] if first_ok else None
        clip_wall = [r["wall_time_s"] for r in clip_ok if r.get("wall_time_s") is not None]
        clip_process = [r["process_time_s"] for r in clip_ok if r.get("process_time_s") is not None]
        per_clip.append(
            {
                "clip_id": clip_id,
                "status": first_ok is not None,
                "reps_ok": len(clip_ok),
                "reps_failed": len(clip_records) - len(clip_ok),
                "audio_duration_s": clip_audio,
                "wer": first_ok.get("wer") if first_ok else None,
                "cer": first_ok.get("cer") if first_ok else None,
                "wall_mean_s": _round(sum(clip_wall) / len(clip_wall), 3) if clip_wall else None,
                "process_median_s": (
                    _round(percentile(clip_process, 0.5), 3) if clip_process else None
                ),
                "rtf": _round(sum(clip_process) / clip_audio, 4)
                if clip_process and clip_audio
                else None,
                "error_code": None if first_ok else clip_records[0].get("error_code"),
            }
        )

    return {
        "experiment_id": cfg.experiment_id,
        "run_id": run_id,
        "system": cfg.system,
        "generated_at": _utc_iso(),
        "seed": cfg.seed,
        "runs": len(records),
        "n_runs_ok": len(ok),
        "n_clips_ok": len(samples),
        # A clip with one failed rep and another successful rep is not a failed
        # clip; only clips with no successful rep count here.
        "n_clips_failed": len(
            {str(r["clip_id"]) for r in failed} - {str(r["clip_id"]) for r in ok}
        ),
        "audio_seconds": _round(audio_seconds, 3),
        "engine_seconds": _round(engine_seconds, 3),
        "wall_seconds": _round(wall_seconds, 3),
        "mean_rtf": _round(sum(r["rtf"] for r in ok if r.get("rtf") is not None) / len(ok), 4)
        if ok
        else None,
        "weighted_rtf": _round(engine_seconds / audio_seconds, 4) if audio_seconds else None,
        "rtfx": _round(audio_seconds / engine_seconds, 2) if engine_seconds else None,
        "wer_micro": wer_ci["point"],
        "wer_ci": wer_ci,
        "cer_micro": cer_ci["point"],
        "cer_ci": cer_ci,
        "term_recall_micro": (
            None if term_ci.get("point") is None else round(1.0 - float(term_ci["point"]), 4)
        ),
        "term_miss_ci": term_ci,
        "term_recall_ci": (
            None
            if term_ci.get("ci_low") is None or term_ci.get("ci_high") is None
            else {
                "point": round(1.0 - float(term_ci["point"]), 4),
                "ci_low": round(1.0 - float(term_ci["ci_high"]), 4),
                "ci_high": round(1.0 - float(term_ci["ci_low"]), 4),
                "ci_level": term_ci["ci_level"],
            }
        ),
        "wer_micro_all_runs": _round(_micro(all_run_samples, "errors", "ref_tokens"), 4),
        "cer_micro_all_runs": _round(_micro(all_run_samples, "char_errors", "ref_chars"), 4),
        "resources": {
            "rss_method": "per-run-process-tree-sampler",
            "rss_interval_s": cfg.rss_interval_s,
            "peak_rss_bytes_max": max(rss_values) if rss_values else None,
            "peak_rss_bytes_median": _round(percentile(rss_values, 0.5), 0) if rss_values else None,
            "peak_pss_bytes_max": max(pss_values) if pss_values else None,
            "peak_pss_available": bool(pss_values),
            "min_mem_available_bytes": min(memory_min_values) if memory_min_values else None,
            "memory_guard_floor_mib": cfg.min_free_mib,
            "memory_guard_trips": sum(
                1 for r in records if (r.get("memory_guard") or {}).get("tripped")
            ),
            "child_peak_rss_crosscheck_bytes": max(
                (
                    r["child_peak_rss_crosscheck_bytes"]
                    for r in ok
                    if r.get("child_peak_rss_crosscheck_bytes") is not None
                ),
                default=None,
            ),
            "child_peak_rss_note": (
                "RUSAGE_CHILDREN high-water mark across all reaped children; "
                "cross-check only, never attributed to one run"
            ),
        },
        "methodology": {
            "process_mode": sorted({str(r.get("process_kind") or "unknown") for r in records}),
            "run_kinds": sorted({str(r.get("run_kind")) for r in records if r.get("run_kind")}),
            "page_cache_controlled": False,
            "ni_wer_margin_pp": cfg.ni_wer_margin_pp,
            "ni_term_margin_pp": cfg.ni_term_margin_pp,
        },
        "percentiles": {
            "wall_s": {
                "p50": _round(percentile(wall_values, 0.50), 3),
                "p95": _round(percentile(wall_values, 0.95), 3),
                "p99": _round(percentile(wall_values, 0.99), 3),
            },
            "process_s": {
                "p50": _round(percentile(process_values, 0.50), 3),
                "p95": _round(percentile(process_values, 0.95), 3),
                "p99": _round(percentile(process_values, 0.99), 3),
            },
        },
        "failures": {"count": len(failed), "by_code": failure_codes},
        "loadavg_end": loadavg_end,
        "clips": per_clip,
    }


# --------------------------------------------------------------------------- #
# Runner
# --------------------------------------------------------------------------- #


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _default_engine_factory(cfg: RunConfig) -> Callable[[], Any]:
    if cfg.engine == "crispasr":
        if cfg.binary is None or cfg.model is None:
            raise BenchmarkError(
                "--binary and --model are required to run the crispasr benchmark",
                code="missing_engine_paths",
            )

        def factory() -> Any:
            return CrispAsrEngine(
                binary=cfg.binary,
                model_path=cfg.model,
                model_id=cfg.model_label,
                threads=cfg.threads,
                timeout_s=cfg.timeout_s,
            )

        return factory

    if cfg.engine in ("faster-whisper", "transformers-whisper", "transformers-cohere"):
        if cfg.model is None:
            raise BenchmarkError(
                "--model is required for an in-process benchmark engine",
                code="missing_engine_paths",
            )
        from bench_engines import build_engine

        def factory() -> Any:
            return build_engine(
                cfg.engine,
                model_path=cfg.model,
                model_id=cfg.model_label,
                threads=cfg.threads,
                quant=cfg.quant,
                dtype=cfg.dtype,
            )

        return factory

    raise BenchmarkError(f"unknown engine: {cfg.engine}", code="unknown_engine")


def _engine_meta(engine: Any, cfg: RunConfig) -> dict[str, Any]:
    return {
        "id": getattr(engine, "id", "unknown"),
        "version": _safe_version(engine),
        "binary_sha256": _safe_sha256(getattr(engine, "binary", None)),
        "threads": cfg.threads,
        "process_mode": getattr(engine, "process_mode", "subprocess"),
        "load_seconds": getattr(engine, "last_load_seconds", None),
        "model_format": getattr(engine, "model_format", None),
    }


def run_experiment(
    cfg: RunConfig,
    *,
    engine_factory: Callable[[], Any] | None = None,
    run_id: str | None = None,
    now: datetime | None = None,
    argv: list[str] | None = None,
    cancel_event: Event | None = None,
    stream: TextIO | None = None,
) -> int:
    """Execute the manifest and write artifacts. Returns a process exit code."""
    out = stream or sys.stdout
    clips = load_manifest(cfg.manifest)
    if cfg.limit is not None:
        if cfg.limit < 1:
            raise BenchmarkError("--limit must be >= 1", code="invalid_limit")
        clips = clips[: cfg.limit]
    manifest_sha256 = sha256_file(cfg.manifest)
    effective_run_id = run_id or cfg.run_id or utc_run_id(now)
    base_out = cfg.out if cfg.out is not None else DEFAULT_OUT_ROOT / cfg.experiment_id
    run_dir = base_out / effective_run_id
    command = argv if argv is not None else list(sys.argv)

    if cfg.dry_run:
        total_seconds = sum(float(c["duration_s"]) for c in clips)
        print(
            f"[dry-run] {cfg.experiment_id}/{effective_run_id}: {len(clips)} clips, "
            f"{total_seconds:.1f}s audio, out={run_dir}",
            file=out,
        )
        return 0

    factory = engine_factory or _default_engine_factory(cfg)
    if run_dir.exists() and any(run_dir.iterdir()) and not (cfg.resume or cfg.force):
        raise BenchmarkError(
            f"run directory is not empty: {run_dir} (use --resume or --force)",
            code="run_dir_not_empty",
        )
    run_dir.mkdir(parents=True, exist_ok=True)
    results_path = run_dir / "results.jsonl"
    run_started_iso = _utc_iso(now)

    meta_engine = factory()
    engine_meta = _engine_meta(meta_engine, cfg)
    if cfg.force or not (run_dir / "manifest.json").is_file():
        _write_json(
            run_dir / "manifest.json",
            build_experiment_manifest(
                cfg,
                manifest_sha256=manifest_sha256,
                clips=clips,
                run_id=effective_run_id,
                created_at=run_started_iso,
                argv=command,
            ),
        )
    if cfg.force or not (run_dir / "fingerprint.json").is_file():
        _write_json(
            run_dir / "fingerprint.json",
            build_fingerprint(
                cfg,
                meta_engine,
                manifest_sha256=manifest_sha256,
                clips=clips,
                run_id=effective_run_id,
                argv=command,
                created_at=run_started_iso,
            ),
        )

    done = completed_pairs(results_path, cfg.system) if cfg.resume else set()
    if cfg.resume:
        print(f"[resume] {len(done)} pairs already recorded in {results_path}", file=out)

    cancel = cancel_event or Event()
    cold_probe: dict[str, Any] | None = None
    if cfg.cold_probe and clips:
        first = clips[0]
        try:
            probe_audio, probe_sha = verify_clip_audio(first, cfg.audio_root)
        except BenchmarkError as exc:
            cold_probe = {
                "status": "unavailable",
                "error_code": exc.code,
                "error_reason": exc.message,
            }
        else:
            probe_request_started = time.perf_counter()
            cold_probe = _measure(
                meta_engine,
                cfg,
                run_id=effective_run_id,
                engine_meta=engine_meta,
                clip=first,
                audio_path=probe_audio,
                audio_sha256=probe_sha,
                rep=0,
                cancel_event=cancel,
                run_kind="cold_uncontrolled",
                page_cache_state="cold_uncontrolled",
            )
            cold_probe["probe_kind"] = "first_call_after_process_start"
            cold_probe["probe_wall_s"] = round(time.perf_counter() - probe_request_started, 3)
            cold_probe["caveat"] = (
                "OS page cache was not controlled (dropping caches needs root and is "
                "not authorized); this is not a cold-cache measurement"
            )
            if (cold_probe.get("memory_guard") or {}).get("tripped"):
                cancel.set()
    # Protocol v0.2: 3 discarded warm-ups per configuration, not per clip.
    # Every CrispASR call is a fresh process, so a run-level warm-up is enough
    # to warm the OS page cache and any in-process kernels.
    if cfg.warmups > 0 and clips:
        first = clips[0]
        try:
            warm_audio, _ = verify_clip_audio(first, cfg.audio_root)
        except BenchmarkError:
            warm_audio = None
        if warm_audio is not None:
            for warmup in range(cfg.warmups):
                if cancel.is_set():
                    break
                try:
                    meta_engine.transcribe_controlled(
                        TranscriptionRequest(
                            audio_path=warm_audio,
                            model=cfg.model_label,
                            language=None if cfg.language == "auto" else cfg.language,
                            transcript_mode=cfg.transcript_mode,
                            word_timestamps=True,
                        ),
                        cancel_event=cancel,
                        timeout_s=cfg.timeout_s,
                    )
                except (VoxmancerError, OSError) as exc:
                    print(f"warmup {warmup + 1} failed: {exc}", file=out)

    new_records: list[dict[str, Any]] = []
    mode = "a" if cfg.resume else "w"
    with results_path.open(mode, encoding="utf-8") as sink:
        for clip in clips:
            clip_id = clip["clip_id"]
            needed = [rep for rep in range(1, cfg.reps + 1) if (clip_id, rep) not in done]
            if not needed:
                print(f"[skip] {clip_id}: all reps already recorded", file=out)
                continue
            if cancel.is_set():
                print("[cancel] stop requested before starting a clip", file=out)
                break
            try:
                audio_path, audio_sha256 = verify_clip_audio(clip, cfg.audio_root)
            except BenchmarkError as exc:
                record = _base_record(
                    cfg,
                    run_id=effective_run_id,
                    engine_meta=engine_meta,
                    clip=clip,
                    rep=needed[0],
                    audio_sha256=str(clip.get("audio_sha256") or None),
                )
                record.update(status="failed", error_code=exc.code, error_reason=exc.message)
                sink.write(json.dumps(record, ensure_ascii=False) + "\n")
                sink.flush()
                new_records.append(record)
                done.add((clip_id, needed[0]))
                print(f"[fail] {clip_id}: {exc.code}", file=out)
                continue

            engine = meta_engine
            clip_meta = engine_meta
            for rep in needed:
                if cancel.is_set():
                    print("[cancel] stop requested; remaining reps skipped", file=out)
                    break
                record = _measure(
                    engine,
                    cfg,
                    run_id=effective_run_id,
                    engine_meta=clip_meta,
                    clip=clip,
                    audio_path=audio_path,
                    audio_sha256=audio_sha256,
                    rep=rep,
                    cancel_event=cancel,
                )
                sink.write(json.dumps(record, ensure_ascii=False) + "\n")
                sink.flush()
                new_records.append(record)
                done.add((clip_id, rep))
                if record["status"] == "ok":
                    print(
                        f"{clip_id} rep {rep}/{cfg.reps}: "
                        f"process={record['process_time_s']}s "
                        f"wall={record['wall_time_s']}s rtf={record['rtf']} "
                        f"wer={record['wer']} "
                        f"rss={record['peak_rss_bytes']}",
                        file=out,
                    )
                else:
                    print(
                        f"{clip_id} rep {rep}/{cfg.reps}: {record['status']} "
                        f"({record['error_code']})",
                        file=out,
                    )
                if (record.get("memory_guard") or {}).get("tripped"):
                    print(
                        f"[abort] memory floor {cfg.min_free_mib} MiB tripped during "
                        f"{clip_id}; stopping the run",
                        file=out,
                    )
                    break
            if cancel.is_set():
                break
    if cold_probe is not None:
        _write_json(run_dir / "cold_probe.json", cold_probe)

    records = new_records
    if cfg.resume:
        records = _read_results(results_path, cfg.system)
    summary = summarize(cfg, run_id=effective_run_id, records=records, loadavg_end=_loadavg())

    if cfg.compare is not None:
        other_records, other_system = _load_comparison(cfg.compare)
        other_samples = score_samples(other_records)
        current_samples = score_samples(records)
        summary["comparisons"] = []
        for metric in ("wer", "cer", "term"):
            if metric == "wer":
                errors_attr, units_attr = "errors", "ref_tokens"
            elif metric == "cer":
                errors_attr, units_attr = "char_errors", "ref_chars"
            else:
                errors_attr, units_attr = "term_missed", "term_expected"
            comparison = paired_bootstrap(
                current_samples,
                other_samples,
                resamples=cfg.bootstrap,
                rng=random.Random(cfg.seed + {"wer": 1, "cer": 2, "term": 3}[metric]),
                errors_attr=errors_attr,
                units_attr=units_attr,
            )
            if metric == "wer":
                comparison["non_inferiority"] = non_inferiority(
                    comparison, margin_pp=cfg.ni_wer_margin_pp, metric="wer"
                )
            elif metric == "term":
                comparison["non_inferiority"] = non_inferiority(
                    comparison, margin_pp=cfg.ni_term_margin_pp, metric="term_miss_rate"
                )
            summary["comparisons"].append(
                {
                    "system_a": cfg.system,
                    "system_b": other_system,
                    "metric": metric,
                    **comparison,
                }
            )
        summary["non_inferiority_rule"] = {
            "difference": "A_minus_B (A = this run, B = --compare run)",
            "wer_margin_pp": cfg.ni_wer_margin_pp,
            "term_miss_margin_pp": cfg.ni_term_margin_pp,
            "rule": (
                "non_inferior only when the whole 95% paired CI is below the margin; "
                "a non-significant difference is NOT equivalence"
            ),
        }

    _write_json(run_dir / "summary.json", summary)
    fingerprint_path = run_dir / "fingerprint.json"
    fingerprint = json.loads(fingerprint_path.read_text(encoding="utf-8"))
    fingerprint["loadavg_end"] = summary["loadavg_end"]
    _write_json(fingerprint_path, fingerprint)

    failures = summary["failures"]["count"]
    print(
        f"done: {summary['n_runs_ok']} ok runs, {failures} failed runs "
        f"({summary['n_clips_ok']} clips scored) -> {run_dir}",
        file=out,
    )
    if failures:
        print(
            f"WARNING: {failures} run(s) failed; see results.jsonl error_code/error_reason",
            file=sys.stderr,
        )
    return 0


def _read_results(path: Path, system: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        if isinstance(record, dict) and record.get("system") == system:
            records.append(record)
    return records


def _load_comparison(path: Path) -> tuple[list[dict[str, Any]], str]:
    if path.is_dir():
        results_path = path / "results.jsonl"
    else:
        results_path = path
    if not results_path.is_file():
        raise BenchmarkError(
            f"comparison results not found: {results_path}", code="compare_not_found"
        )
    records = [
        json.loads(line)
        for line in results_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    systems = sorted({str(r.get("system")) for r in records if isinstance(r, dict)})
    if not systems:
        raise BenchmarkError("comparison results contain no records", code="compare_empty")
    system = systems[0]
    return [r for r in records if isinstance(r, dict) and r.get("system") == system], system


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Reproducible M4 multi-clip benchmark runner")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--audio-root", type=Path, required=True)
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument(
        "--engine",
        default="crispasr",
        choices=["crispasr", "faster-whisper", "transformers-whisper", "transformers-cohere"],
    )
    parser.add_argument("--dtype", default="float32", choices=["float32", "bfloat16"])
    parser.add_argument("--min-free-mib", type=float, default=MEMORY_FLOOR_MIB)
    parser.add_argument("--rss-interval-s", type=float, default=0.05)
    parser.add_argument("--ni-wer-margin-pp", type=float, default=0.5)
    parser.add_argument("--ni-term-margin-pp", type=float, default=2.0)
    parser.add_argument(
        "--no-cold-probe",
        dest="cold_probe",
        action="store_false",
        help="skip the first-call probe written to cold_probe.json",
    )
    parser.set_defaults(cold_probe=True)
    parser.add_argument("--experiment-id", required=True)
    parser.add_argument("--system", default="S1")
    parser.add_argument("--model-label", default="nano")
    parser.add_argument("--quant", default="q8_0")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--language", default="es")
    parser.add_argument("--warmups", type=int, default=3)
    parser.add_argument("--reps", type=int, default=5)
    parser.add_argument("--bootstrap", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=20261210)
    parser.add_argument("--timeout-s", type=float, default=3600.0)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--hypothesis", default=None)
    parser.add_argument("--notes", default="")
    parser.add_argument("--transcript-mode", default="verbatim", choices=["verbatim", "clean"])
    parser.add_argument("--run-id", default=None)
    parser.add_argument(
        "--compare",
        type=Path,
        default=None,
        help="another run directory or results.jsonl for a paired A-B bootstrap",
    )
    return parser.parse_args(argv)


def _config_from_args(args: argparse.Namespace) -> RunConfig:
    return RunConfig(
        manifest=args.manifest,
        audio_root=args.audio_root,
        binary=args.binary,
        model=args.model,
        experiment_id=args.experiment_id,
        system=args.system,
        model_label=args.model_label,
        quant=args.quant,
        threads=args.threads,
        language=args.language,
        warmups=args.warmups,
        reps=args.reps,
        bootstrap=args.bootstrap,
        seed=args.seed,
        timeout_s=args.timeout_s,
        out=args.out,
        limit=args.limit,
        resume=args.resume,
        force=args.force,
        dry_run=args.dry_run,
        hypothesis=args.hypothesis,
        notes=args.notes,
        transcript_mode=args.transcript_mode,
        run_id=args.run_id,
        compare=args.compare,
        engine=args.engine,
        dtype=args.dtype,
        min_free_mib=args.min_free_mib,
        rss_interval_s=args.rss_interval_s,
        ni_wer_margin_pp=args.ni_wer_margin_pp,
        ni_term_margin_pp=args.ni_term_margin_pp,
        cold_probe=args.cold_probe,
    )


def main(argv: list[str] | None = None) -> int:
    raw = sys.argv[1:] if argv is None else argv
    args = _parse_args(raw)
    cfg = _config_from_args(args)
    cancel = Event()

    def _handle_signal(signum: int, frame: Any) -> None:  # noqa: ARG001
        cancel.set()

    try:
        signal.signal(signal.SIGINT, _handle_signal)
        signal.signal(signal.SIGTERM, _handle_signal)
    except (ValueError, OSError):
        pass
    try:
        return run_experiment(
            cfg,
            run_id=cfg.run_id,
            argv=[sys.executable, str(Path(__file__).resolve()), *raw],
            cancel_event=cancel,
        )
    except BenchmarkError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
