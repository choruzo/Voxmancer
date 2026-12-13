"""Interleaved local HTTP and 1x Live latency on synthetic M7 speech (NFR-10)."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import random
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import wave
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any

import httpx
import live_replay
import m4
from procmon import (
    ProcessTreeSampler,
    mem_available_bytes,
    process_tree,
    read_hwm_bytes,
    read_pss_bytes,
    read_rss_bytes,
)
from run import percentile
from soak_observer import _temperature

from voxmancer.audio.probe import probe, sha256_file
from voxmancer.engines.crispasr import CrispAsrEngine

ROOT = Path(__file__).resolve().parents[2]
MODEL = "cohere-transcribe-2.0-nano"
MANIFESTS = ROOT / "deploy/models/manifests"
CASES = {"file": [1, 3, 5], "live": [3, 5], "partials": [3, 5]}
RESIDENT_CASES = {"first": [1], **CASES, "file": [1, 3, 5, 15]}


def digest(data: object) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def write(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


def verified(path: Path, name: str) -> Path:
    manifest = json.loads((MANIFESTS / f"{name}.json").read_text())
    if not path.is_file() or sha256_file(path) != manifest["sha256"]:
        raise ValueError(f"missing or incorrect {name}")
    return path


@contextmanager
def serve(
    src: Path, data: Path, binary: Path, model: Path, *, resident: bool = False
) -> Iterator[tuple[httpx.Client, int]]:
    # Private, empty data directory and an ephemeral loopback port per build.
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(data),
        "PYTHONPATH": os.pathsep.join([str(src), str(Path(__file__).resolve().parent)]),
        "VOXMANCER_ENGINE": "crispasr-cli",
        "VOXMANCER_TEST_MODE": "true",
        "VOXMANCER_DATA_DIR": str(data),
        "VOXMANCER_CRISPASR_BIN": str(binary),
        "VOXMANCER_CRISPASR_MODEL": str(model),
        "VOXMANCER_CRISPASR_THREADS": "4",
        "VOXMANCER_CRISPASR_SHA256": sha256_file(binary),
        "OMP_NUM_THREADS": "4",
    }
    data.mkdir(mode=0o700)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        cmd = [
            sys.executable,
            "-m",
            "uvicorn",
            "resident_probe:create_app" if resident else "voxmancer.api.app:create_app",
            "--factory",
            "--fd",
            str(sock.fileno()),
            "--no-access-log",
            "--log-level",
            "error",
        ]
        proc = subprocess.Popen(cmd, cwd=data, env=env, pass_fds=(sock.fileno(),))
        try:
            with httpx.Client(base_url=url, trust_env=False, timeout=30) as client:
                for _ in range(150):
                    if proc.poll() is not None:
                        raise RuntimeError("local API failed to start")
                    try:
                        ready = client.get("/ready")
                        if ready.is_success:
                            expected = "crispasr-server" if resident else "crispasr-cli"
                            if [e["id"] for e in ready.json()["engines"]] != [expected]:
                                raise RuntimeError("unexpected engine")
                            break
                    except httpx.ConnectError:
                        pass
                    time.sleep(0.1)
                else:
                    raise RuntimeError("local API unavailable")
                yield client, proc.pid
        finally:
            proc.terminate()
            proc.wait(timeout=45)
            if resident and (data / "startup.json").exists():
                worker = json.loads((data / "startup.json").read_text())["pid"]
                if read_rss_bytes(worker) is not None:
                    raise RuntimeError("resident process survived API shutdown")


def measure(client: httpx.Client, path: Path, scenario: str) -> dict[str, Any]:
    if scenario in ("file", "first"):
        files = {"file": ("sample.wav", path.read_bytes(), "audio/wav")}
        data = {
            "language": "es",
            "model": MODEL,
            "response_format": "verbose_json",
            "timestamp_granularities[]": "word",
        }
        start = time.monotonic()
        response = client.post("/v1/audio/transcriptions", files=files, data=data)
        elapsed = time.monotonic() - start
        payload = response.raise_for_status().json()
        if not payload["text"] or not any(s["words"] for s in payload["segments"]):
            raise ValueError("empty output")
        return {"e2e_s": elapsed, "output_sha256": digest(payload)}

    args = argparse.Namespace(
        run_id="short",
        base_url=str(client.base_url).rstrip("/"),
        wav=str(path),
        api_key=None,
        model=MODEL,
        engine=None,
        language="es",
        frame_ms=100,
        no_partials=scenario == "live",
        realtime_factor=1,
        timeout=30,
    )
    result = asyncio.run(asyncio.wait_for(live_replay.run(args), 45))
    if (
        not result.complete
        or result.errors
        or not result.finals
        or not result.text
        or result.frames_received != result.frames_sent
        or not result.segments_sha256
    ):
        raise ValueError("incomplete replay")
    return {
        "first_partial_s": next(iter(result.partial_latencies_s), None),
        "final_s": result.final_latencies_s,
        "ready_s": result.ready_s,
        "completed_s": result.completed_s,
        "rtf_sustained": result.rtf_sustained,
        "partial_count": len(result.partials),
        "frames_sent": result.frames_sent,
        "frames_received": result.frames_received,
        "warnings": [w.get("code") for w in result.warnings],
        "output_sha256": digest([result.text, result.segments_sha256]),
    }


def summary(out: Path) -> None:
    """Keep warmups and failures in the raw log, and compare complete pairs only."""
    plan = json.loads((out / "manifest.json").read_text())
    rows = [json.loads(line) for line in (out / "results.jsonl").read_text().splitlines()]
    measured = [r for r in rows if r["rep"] >= 0]
    failed = sum(r["status"] != "ok" for r in rows)
    stats: dict[str, Any] = {
        "measured": len(measured),
        "failures_including_warmups": failed,
        "cases": [],
    }
    if plan.get("experiment_id") == "resident-latency":
        for r in measured:
            server = r["system"] == "B"
            warm = server and r["scenario"] != "first"
            if (
                r["process_kind"] != ("server" if server else "cli")
                or r["model_resident"] != warm
                or r["run_kind"]
                != ("warm_page_cache_uncontrolled" if warm else "cold_uncontrolled")
            ):
                raise ValueError("unexpected process or residency for this scenario")
        first = [r for r in measured if r["system"] == "B" and r["scenario"] == "first"]
        warm_runs = [r for r in measured if r["model_resident"]]
        stats["server"] = {
            "median_startup_s": statistics.median(r["cold_start_s"] for r in first),
            "median_ready_rss_bytes": statistics.median(r["ready_rss_bytes"] for r in first),
            "median_warm_rss_bytes": statistics.median(r["worker_rss_bytes"] for r in warm_runs),
            "max_worker_hwm_bytes": max(r["worker_hwm_bytes"] for r in warm_runs),
        }
    for mode, durations in plan["scenario"].items():
        metrics = {
            "first": ["e2e_s"],
            "file": ["e2e_s"],
            "live": ["final_s"],
            "partials": ["first_partial_s", "final_s"],
        }
        for field in metrics[mode]:
            deltas = []
            for seconds in durations:
                group = [
                    r
                    for r in measured
                    if r["scenario"] == mode and r["audio_duration_s"] == seconds
                ]
                hashes = {r.get("output_sha256") for r in group}
                matching = None not in hashes and len(hashes) == 1
                case: dict[str, Any] = {
                    "mode": mode,
                    "seconds": seconds,
                    "metric": field,
                    "same_output": matching,
                }
                means = []
                for side in plan["systems"]:
                    runs = [r for r in group if r["system"] == side and r["status"] == "ok"]
                    values = [
                        t
                        for r in runs
                        for t in (r[field] if field == "final_s" else [r[field]])
                        if t is not None
                    ]
                    reps = sorted(r["rep"] for r in runs)
                    if reps != list(range(plan["reps"])) or len(values) != len(runs):
                        raise ValueError(
                            f"{mode}/{seconds}/{side}: expected one value per repetition"
                        )
                    p25, p50, p75, p95, p99 = (
                        percentile(values, q) for q in (0.25, 0.5, 0.75, 0.95, 0.99)
                    )
                    assert p75 is not None and p25 is not None
                    means.append(statistics.mean(values))
                    case[side] = {
                        "n": len(values),
                        "p50": p50,
                        "iqr": p75 - p25,
                        "p95": p95,
                        "p99": p99,
                    }
                    if field == "e2e_s":
                        case[side]["mean_and_weighted_rtf"] = means[-1] / seconds
                case["delta_p50_s"] = case["B"]["p50"] - case["A"]["p50"]
                deltas.append(means[1] - means[0])
                stats["cases"].append(case)
            rng = random.Random(plan["seed"])
            samples = [
                statistics.mean(rng.choices(deltas, k=len(deltas)))
                for _ in range(plan["bootstrap"]["resamples"])
            ]
            stats[f"{mode}_{field}"] = {
                "mean_delta_s": statistics.mean(deltas),
                "ci95": [percentile(samples, q) for q in (0.025, 0.975)]
                if mode != "first"
                else None,
            }
    write(out / "summary.json", stats)
    if failed or not all(case["same_output"] for case in stats["cases"]):
        raise ValueError("failed requests or final output mismatch")


def worker_memory(worker: int, api_pid: int) -> dict[str, int | None]:
    if worker not in process_tree(api_pid) or worker == api_pid:
        raise RuntimeError("resident worker missing")
    return {
        "worker_rss_bytes": read_rss_bytes(worker),
        "worker_pss_bytes": read_pss_bytes(worker),
        "worker_hwm_bytes": read_hwm_bytes(worker),
    }


def sample(
    client: httpx.Client, pid: int, path: Path, scenario: str, startup: Path | None
) -> dict[str, Any]:
    warm = startup is not None and startup.exists()
    before = startup.read_bytes() if warm and startup is not None else None
    row: dict[str, Any] = {
        "scenario": scenario,
        "run_kind": "warm_page_cache_uncontrolled" if warm else "cold_uncontrolled",
        "process_kind": "server" if startup is not None else "cli",
        "page_cache_controlled": False,
        "page_cache_state": "unknown",
        "model_resident": warm,
        "load_time_s": None,
        "load_time_reason": "startup includes warmup and health polling"
        if startup is not None
        else "CLI does not separate model load",
    }
    sampler = ProcessTreeSampler()
    sampler.start_for_pid(pid)
    try:
        row.update(measure(client, path, scenario), status="ok")
    except Exception as exc:
        row.update(status="error", error_code=type(exc).__name__)
    finally:
        stats = sampler.stop()
    row.update(
        api_tree_rss_bytes=stats.peak_rss_bytes,
        api_tree_pss_bytes=stats.peak_pss_bytes,
        api_hwm_bytes=stats.root_peak_hwm_bytes,
        min_free_bytes=stats.min_mem_available_bytes,
        sampler_cpu_s=stats.sampler_cpu_s,
        samples=stats.samples,
    )
    if startup is not None and row["status"] == "ok":
        record = startup.read_bytes()
        if warm and before != record:
            row.update(status="error", error_code="worker_restarted")
        meta = json.loads(record)
        row.update(worker_memory(meta["pid"], pid))
        if not warm:
            row.update(cold_start_s=meta["startup_s"], ready_rss_bytes=meta["ready_rss_bytes"])
    return row


def run(args: argparse.Namespace, work: Path) -> None:
    validation = args.validation.resolve()
    binary = verified(validation / "engines/crispasr-linux-x86_64/crispasr", "crispasr-0.8.57")
    model = verified(validation / "models/asr/cohere-transcribe-2-nano-q4_k.gguf", MODEL + "-q4_k")
    cases = RESIDENT_CASES if args.resident else CASES
    sources = {
        "A": ROOT / "src" if args.resident else args.baseline_src.resolve(),
        "B": ROOT / "src",
    }
    for src in sources.values():
        if not (src / "voxmancer/api/app.py").is_file():
            raise ValueError("invalid source directory")
    clips: list[dict[str, Any]] = []
    for seconds in sorted(set().union(*cases.values())):
        fixture = "es-015s.wav" if seconds == 15 else "es-005s.wav"
        with wave.open(str(validation / "fixtures" / fixture), "rb") as wav:
            path = work / f"{seconds}.wav"
            with wave.open(str(path), "wb") as target:
                target.setparams(wav.getparams())
                target.writeframes(wav.readframes(seconds * 16000))
            if probe(path).duration_s != seconds:
                raise ValueError("invalid M7 speech fixture")
            clips.append({"duration_s": seconds, "sha256": sha256_file(path), "license": "M7 TTS"})
    out = args.out
    out.mkdir(parents=True, exist_ok=False)
    cfg = m4.RunConfig(
        manifest=out / "manifest.json",
        audio_root=work,
        binary=binary,
        model=model,
        quant="q4_k",
        dtype="GGUF Q4_K",
        cold_probe=args.resident,
        system="S2",
        experiment_id="resident-latency" if args.resident else "short-latency",
        hypothesis="Lower file, first partial and final latency with identical finals",
    )
    engine = CrispAsrEngine(binary=binary, model_path=model)
    meta: dict[str, Any] = dict(
        manifest_sha256=digest(clips),
        clips=clips,
        run_id=out.name,
        created_at=m4._utc_iso(),
        argv=["short_latency.py", "--resident"] if args.resident else ["short_latency.py"],
    )
    manifest = m4.build_experiment_manifest(cfg, **meta)
    manifest.update(
        systems=list(sources),
        scenario=cases,
        clips=clips,
        host_id=args.host_id,
        warmup="3 per scenario and system using the longest case",
        order="A/B interleaved",
        run_kind=["cold_uncontrolled", "warm_page_cache_uncontrolled"]
        if args.resident
        else ["cold_uncontrolled"],
        controls={
            **manifest["controls"],
            "concurrency": 1,
            "frame_ms": 100,
            "realtime_factor": 1,
            "partials_interval_ms": 1200,
            "mem_floor_mib": 1024,
        },
    )
    if args.resident:
        manifest["system_details"] = {
            "A": "current CLI per inference",
            "B": "one resident server, lazily started, fresh API per first case",
        }
    write(cfg.manifest, manifest)
    fp = m4.build_fingerprint(cfg, engine, **meta)
    fp.update(
        host_id=args.host_id,
        temperature_start_c=_temperature(),
        cgroup={
            key: (Path("/sys/fs/cgroup") / key).read_text().strip()
            for key in ("cpu.max", "memory.max")
            if (Path("/sys/fs/cgroup") / key).exists()
        },
        sources={
            k: digest(
                {
                    str(p.relative_to(src)): sha256_file(p)
                    for p in sorted((src / "voxmancer").rglob("*.py"))
                }
            )
            for k, src in sources.items()
        },
        energy_j=None,
        energy_reason="no per-job sensor",
        child_env={
            "OMP_NUM_THREADS": "4",
            "OPENBLAS_NUM_THREADS": None,
            "CRISPASR_GGUF_REPACK": "0 for A partials up to 5s, otherwise unset"
            if args.resident
            else "0 for B partials up to 5s, otherwise unset",
        },
    )
    if args.resident:
        fp["resident_engine"] = {
            **fp["engine"],
            "id": "crispasr-server",
            "process_mode": "HTTP loopback",
            "server_workers": 1,
            "warmup": "default",
        }
        fp["harness"] = {
            name: sha256_file(Path(__file__).with_name(name))
            for name in ("short_latency.py", "resident_probe.py", "live_replay.py")
        }
    write(out / "fingerprint.json", fp)
    with ExitStack() as stack, (out / "results.jsonl").open("x") as stream:
        servers: dict[str, tuple[httpx.Client, int]] = {}
        for scenario, durations in cases.items():
            for rep in range(-cfg.warmups, cfg.reps):
                for seconds in durations[-1:] if rep < 0 else durations:
                    for side, src in sources.items():
                        resident = args.resident and side == "B"
                        fresh = scenario == "first"
                        data = work / (f"{side}-{rep}" if fresh else side)
                        if (mem_available_bytes() or 0) < 1024**3:
                            raise RuntimeError("memory floor reached")
                        with ExitStack() as once:
                            if fresh or side not in servers:
                                owner = once if fresh else stack
                                server = owner.enter_context(
                                    serve(src, data, binary, model, resident=resident)
                                )
                                if not fresh:
                                    servers[side] = server
                            else:
                                server = servers[side]
                            row = sample(
                                *server,
                                work / f"{seconds}.wav",
                                scenario,
                                data / "startup.json" if resident else None,
                            )
                            row.update(
                                system=side, rep=rep, audio_duration_s=seconds, host_id=args.host_id
                            )
                            print(json.dumps(row), file=stream, flush=True)
                            if (row["min_free_bytes"] or 0) < 1024**3:
                                raise RuntimeError("memory floor reached")
                            if row["status"] != "ok":
                                raise RuntimeError(f"{scenario}/{side}: {row['error_code']}")
                print(scenario, rep, flush=True)
        if args.resident:
            time.sleep(2)
            worker = json.loads((work / "B/startup.json").read_text())["pid"]
            fp["resident_after_2s_idle"] = worker_memory(worker, servers["B"][1])
    fp.update(loadavg_end=os.getloadavg(), temperature_end_c=_temperature())
    write(out / "fingerprint.json", fp)
    summary(out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    experiment = parser.add_mutually_exclusive_group(required=True)
    experiment.add_argument("--baseline-src", type=Path)
    experiment.add_argument(
        "--resident", action="store_true", help="compare current CLI to resident server"
    )
    parser.add_argument("--validation", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--host-id", required=True)
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1"
    os.environ["OMP_NUM_THREADS"] = "4"
    with tempfile.TemporaryDirectory() as tmp:
        run(parser.parse_args(), Path(tmp))
