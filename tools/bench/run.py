#!/usr/bin/env python3
"""Reproducible CPU benchmark for Voxmancer M1.

Measures wall time, engine-reported inference time, child RSS and WER/CER for
one engine/model/audio combination. Writes results.jsonl and fingerprint.json.

Usage:
  python tools/bench/run.py \
    --binary /path/crispasr --model /path/model.gguf \
    --audio /path/clip.wav --language es \
    --reference-text "transcript..." --reps 5 --out benchmarks/m1/run1
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import resource
import statistics
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from scoring import cer, wer  # noqa: E402

from voxmancer.audio.probe import probe, sha256_file  # noqa: E402
from voxmancer.engines.crispasr import CrispAsrEngine  # noqa: E402
from voxmancer.models import TranscriptionRequest, VoxmancerError  # noqa: E402
from voxmancer.transcripts.validate import validate_result  # noqa: E402


def cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def mem_total_gib() -> float | None:
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                return round(int(line.split()[1]) / 1024 / 1024, 1)
    except (OSError, ValueError, IndexError):
        pass
    return None


def percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def child_peak_rss_mb() -> float:
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    # Linux reports KiB; macOS reports bytes. This benchmark targets Linux.
    return round(usage.ru_maxrss / 1024, 1)


def fingerprint(args: argparse.Namespace, engine: CrispAsrEngine, audio_sha: str) -> dict:
    return {
        "run_id": datetime.now(UTC).strftime("%Y-%m-%dT%H-%M-%SZ"),
        "created_at": datetime.now(UTC).isoformat(),
        "host": {
            "cpu": cpu_model(),
            "ram_gib": mem_total_gib(),
            "kernel": platform.release(),
            "os": platform.platform(),
            "python": platform.python_version(),
            "loadavg": list(os.getloadavg()),
        },
        "engine": {
            "id": engine.id,
            "version": engine.version(),
            "binary_sha256": sha256_file(engine.binary),
            "threads": engine.threads,
            "mode": args.mode,
            "beam_size": args.beam_size,
        },
        "model": {
            "id": engine.model_id,
            "path_name": engine.model_path.name,
            "sha256": sha256_file(engine.model_path),
            "quant": args.quant,
        },
        "audio": {
            "path_name": Path(args.audio).name,
            "sha256": audio_sha,
            "duration_s": probe(Path(args.audio)).duration_s,
            "language": args.language,
        },
        "reference": {
            "source": "file" if args.reference else ("inline" if args.reference_text else None)
        },
        "notes": args.notes,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--model-id", default="cohere-transcribe-2.0-nano")
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--language", default="es")
    parser.add_argument("--mode", default="verbatim", choices=["verbatim", "clean"])
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--beam-size", type=int, default=None)
    parser.add_argument("--quant", default="q8_0")
    parser.add_argument("--reference", type=Path, help="UTF-8 file with the reference transcript")
    parser.add_argument("--reference-text", help="reference transcript inline")
    parser.add_argument("--reps", type=int, default=5)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--notes", default="")
    args = parser.parse_args()

    reference = ""
    if args.reference:
        reference = args.reference.read_text(encoding="utf-8").strip()
    elif args.reference_text:
        reference = args.reference_text.strip()

    engine = CrispAsrEngine(
        binary=args.binary,
        model_path=args.model,
        model_id=args.model_id,
        threads=args.threads,
        timeout_s=3600.0,
    )
    audio_sha = sha256_file(args.audio)
    args.out.mkdir(parents=True, exist_ok=True)
    fp = fingerprint(args, engine, audio_sha)
    (args.out / "fingerprint.json").write_text(
        json.dumps(fp, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    request = TranscriptionRequest(
        audio_path=args.audio,
        model=args.model_id,
        language=None if args.language == "auto" else args.language,
        transcript_mode=args.mode,
        word_timestamps=True,
        beam_size=args.beam_size,
    )

    for index in range(args.warmup):
        try:
            engine.transcribe(request)
        except VoxmancerError as exc:
            print(f"warmup {index + 1} failed: {exc.code}: {exc.message}", file=sys.stderr)

    records: list[dict] = []
    results_path = args.out / "results.jsonl"
    with results_path.open("w", encoding="utf-8") as sink:
        for index in range(args.reps):
            started = time.perf_counter()
            record: dict = {
                "run_id": fp["run_id"],
                "system": engine.id,
                "model": engine.model_id,
                "audio_sha256": audio_sha,
                "language": args.language,
                "mode": args.mode,
                "rep": index + 1,
            }
            try:
                result = engine.transcribe(request)
                validate_result(result)
                wall_s = engine.last_wall_seconds or (time.perf_counter() - started)
                engine_s = engine.last_engine_seconds
                effective_s = engine_s if engine_s is not None else wall_s
                record.update(
                    {
                        "status": "ok",
                        "audio_duration_s": round(result.duration_s, 3),
                        "wall_s": round(wall_s, 3),
                        "engine_s": round(engine_s, 3) if engine_s is not None else None,
                        "rtf": round(effective_s / result.duration_s, 4),
                        "rtfx": round(result.duration_s / effective_s, 2),
                        "segments": len(result.segments),
                        "words": sum(len(s.words) for s in result.segments),
                        "word_resolution_ms": result.word_timestamps.resolution_ms,
                        "peak_rss_mb": child_peak_rss_mb(),
                        "text": result.text,
                        "reference": reference,
                        "wer": wer(reference, result.text) if reference else None,
                        "cer": cer(reference, result.text) if reference else None,
                        "warnings": result.warnings,
                    }
                )
            except VoxmancerError as exc:
                record.update(
                    {
                        "status": "error",
                        "error_code": exc.code,
                        "error_message": exc.message,
                        "wall_s": round(time.perf_counter() - started, 3),
                    }
                )
            sink.write(json.dumps(record, ensure_ascii=False) + "\n")
            sink.flush()
            records.append(record)
            status = record["status"]
            if status == "ok":
                print(
                    f"rep {index + 1}/{args.reps}: wall={record['wall_s']}s "
                    f"engine={record['engine_s']}s rtf={record['rtf']} "
                    f"wer={record['wer']} rss={record['peak_rss_mb']}MB"
                )
            else:
                print(f"rep {index + 1}/{args.reps}: {record['error_code']}", file=sys.stderr)

    ok = [r for r in records if r["status"] == "ok"]
    rtfs = [r["rtf"] for r in ok if r["rtf"] is not None]
    summary = {
        "run_id": fp["run_id"],
        "reps_ok": len(ok),
        "reps_error": len(records) - len(ok),
        "rtf_median": round(statistics.median(rtfs), 4) if rtfs else None,
        "rtf_p10": round(percentile(rtfs, 0.10), 4) if rtfs else None,
        "rtf_p90": round(percentile(rtfs, 0.90), 4) if rtfs else None,
        "rtfx_median": round(1 / statistics.median(rtfs), 2) if rtfs else None,
        "wall_median_s": round(statistics.median([r["wall_s"] for r in ok]), 3) if ok else None,
        "engine_median_s": (
            round(statistics.median([r["engine_s"] for r in ok if r["engine_s"] is not None]), 3)
            if any(r["engine_s"] is not None for r in ok)
            else None
        ),
        "peak_rss_max_mb": max((r["peak_rss_mb"] for r in ok), default=None),
        "wer_median": (
            round(statistics.median([r["wer"] for r in ok if r["wer"] is not None]), 4)
            if any(r["wer"] is not None for r in ok)
            else None
        ),
    }
    (args.out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
