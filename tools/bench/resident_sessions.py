"""ADR 0028. Two concurrent 1x Live sessions and interleaved file jobs, on CPU."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import sqlite3
import tempfile
import time
import wave
from pathlib import Path
from typing import Any

import concurrency
import httpx
import live_replay
import m4
from procmon import mem_available_bytes, process_tree, read_rss_bytes
from run import percentile
from short_latency import MODEL, ROOT, digest, measure, verified, write

from voxmancer.audio.probe import probe, sha256_file
from voxmancer.engines.crispasr import CrispAsrEngine

ENGINE = "crispasr-server"
IDLE = 15


def _workers(pid: int) -> dict[int, int]:
    result = {}
    for child in process_tree(pid):
        try:
            if (Path("/proc") / str(child) / "comm").read_text().strip() == "crispasr":
                result[child] = read_rss_bytes(child) or 0
        except FileNotFoundError:
            continue
    return result


def distribution(values: list[float]) -> dict[str, Any]:
    return dict(
        n=len(values), **{f"p{q}": percentile(values, q / 100) for q in (25, 50, 75, 95, 99)}
    )


async def exercise(
    pid: int, client: httpx.Client, clip: Path, live: Path, out: Path, cycles: int
) -> None:
    start = time.monotonic()
    reference = None
    samples: list[dict[str, Any]] = []
    workers: set[int] = set()
    rows: list[dict[str, Any]] = []

    def record(**row: Any) -> None:
        rows.append(row)
        with (out / "results.jsonl").open("a") as stream:
            print(json.dumps(row), file=stream)

    async def monitor() -> None:
        with (out / "memory.jsonl").open("x") as stream:
            while True:
                active = _workers(pid)
                workers.update(active)
                free = mem_available_bytes() or 0
                sample = dict(
                    t=round(time.monotonic() - start, 2),
                    workers=len(active),
                    rss=sum(active.values()),
                    api_rss=read_rss_bytes(pid),
                    free=free,
                )
                print(json.dumps(sample), file=stream, flush=True)
                samples.append(sample)
                if free < 1024**3 or len(active) > 2:
                    raise RuntimeError("safety threshold breached")
                await asyncio.sleep(0.95)

    async def burst(stage: str, rep: int, count: int) -> None:
        nonlocal reference
        began = time.monotonic()
        results = await asyncio.gather(
            *[asyncio.to_thread(measure, client, clip, "file") for _ in range(count)]
        )
        elapsed = time.monotonic() - began
        reference = reference or results[0]["output_sha256"]
        ok = all(r["output_sha256"] == reference for r in results)
        record(
            stage=stage,
            rep=rep,
            count=count,
            elapsed_s=elapsed,
            t_s=began - start,
            latencies_s=[r["e2e_s"] for r in results],
            output_sha256=reference,
            same_output=ok,
        )
        if not ok:
            raise RuntimeError("inconsistent file responses")

    async def replay(partials: bool) -> None:
        args = argparse.Namespace(
            run_id="resident",
            base_url=str(client.base_url).rstrip("/"),
            wav=str(live),
            api_key=None,
            model=MODEL,
            engine=ENGINE,
            language="es",
            frame_ms=100,
            no_partials=not partials,
            realtime_factor=1,
            timeout=60,
        )
        result = await asyncio.wait_for(live_replay.run(args), cycles * 6 + 90)
        record(
            stage="live",
            partials=partials,
            seconds=result.duration_s,
            wall_s=result.wall_s,
            ready_s=result.ready_s,
            completed_s=result.completed_s,
            frames_sent=result.frames_sent,
            frames_received=result.frames_received,
            final_s=result.final_latencies_s,
            first_partial_s=next(iter(result.partial_latencies_s), None),
            partial_count=len(result.partials),
            final_count=len(result.finals),
            errors=[e.get("code") for e in result.errors],
            warnings=[e.get("code") for e in result.warnings],
            rtf_sustained=result.rtf_sustained,
            complete=result.complete,
            output_sha256=digest([result.text, result.segments_sha256]),
        )
        if (
            result.errors
            or not result.complete
            or not result.text
            or not result.finals
            or result.frames_sent != result.frames_received
            or result.frames_sent != cycles * 60
            or (partials and not result.partials)
        ):
            raise RuntimeError("incomplete replay")

    async def mixed() -> None:
        origin = time.monotonic()
        for i in range(0, cycles * 6 - 6, 30):
            await asyncio.sleep(max(0, origin + i + 4 - time.monotonic()))
            await burst("mixed", i // 30, 2)
            print("mixed", i, len(_workers(pid)), flush=True)

    async with asyncio.TaskGroup() as group:
        monitor_task = group.create_task(monitor())
        for i in range(3):
            await burst("warmup", i, 2)
        for i in range(5):
            for count in (1, 2, 4):
                await burst("burst", i, count)
        print("starting Live", flush=True)
        async with asyncio.TaskGroup() as streams:
            streams.create_task(replay(False))
            streams.create_task(replay(True))
            streams.create_task(mixed())
        await asyncio.sleep(IDLE + 1.5)
        idle_empty = not _workers(pid)
        await burst("reload", 0, 1)
        reloaded = len(_workers(pid))
        monitor_task.cancel()
    sessions = [r for r in rows if r["stage"] == "live"]
    summary = dict(
        file_latency={
            str(level): distribution(
                [
                    t
                    for r in rows
                    if r["stage"] == "burst" and r["count"] == level
                    for t in r["latencies_s"]
                ]
            )
            for level in (1, 2, 4)
        },
        during_live=distribution(
            [t for r in rows if r["stage"] == "mixed" for t in r["latencies_s"]]
        ),
        sessions=[{**r, "final_s": distribution(r["final_s"])} for r in sessions],
        live_parity=len({r["output_sha256"] for r in sessions}) == 1,
        peak_workers=max(s["workers"] for s in samples),
        peak_worker_rss=max(int(s["rss"]) for s in samples),
        min_available=min(s["free"] for s in samples),
        samples=len(samples),
        distinct_workers=len(workers),
        idle_empty=idle_empty,
        reloaded=reloaded,
    )
    write(out / "summary.json", summary)
    if (
        not idle_empty
        or reloaded != 1
        or summary["peak_workers"] != 2
        or not summary["live_parity"]
    ):
        raise RuntimeError("worker lifecycle or parity check failed")


def run(validation: Path, out: Path, work: Path, cycles: int, via_api: bool) -> None:
    binary = verified(validation / "engines/crispasr-linux-x86_64/crispasr", "crispasr-0.8.57")
    model = verified(validation / "models/asr/cohere-transcribe-2-nano-q4_k.gguf", MODEL + "-q4_k")
    clip = validation / "fixtures/es-005s.wav"
    live = work / "stream.wav"
    if probe(clip).duration_s != 5:
        raise ValueError("invalid M7 clip")
    with wave.open(str(clip), "rb") as src, wave.open(str(live), "wb") as target:
        target.setparams(src.getparams())
        block = src.readframes(80000) + bytes(32000)
        for _ in range(cycles):
            target.writeframesraw(block)
    if probe(live).duration_s != cycles * 6:
        raise ValueError("invalid stream duration")
    out.mkdir(parents=True, exist_ok=False)
    clips = [
        dict(sha256=sha256_file(p), license="M7 TTS", duration_s=probe(p).duration_s)
        for p in (clip, live)
    ]
    cfg = m4.RunConfig(
        manifest=out / "manifest.json",
        audio_root=work,
        binary=binary,
        model=model,
        quant="q4_k",
        dtype="GGUF Q4_K",
        experiment_id="resident-sessions",
        cold_probe=False,
        hypothesis="Two isolated Live streams survive concurrent file bursts and idle eviction",
    )
    meta: dict[str, Any] = dict(
        manifest_sha256=digest(clips),
        clips=clips,
        run_id=out.name,
        created_at=m4._utc_iso(),
        argv=["resident_sessions.py", "--cycles", str(cycles)] + (["--via-api"] if via_api else []),
    )
    manifest = m4.build_experiment_manifest(cfg, **meta)
    manifest.update(
        systems=[ENGINE],
        clips=clips,
        workers=2,
        concurrency=[1, 2, 4],
        warmup="3 bursts of 2",
        live_sessions=2,
        frame_ms=100,
        realtime_factor=1,
        live_repetitions=1,
        idle_s=IDLE,
        idle_source="api" if via_api else "environment",
        order="1/2/4 x 5 then simultaneous Live and files then idle and reload",
        run_kind=["cold_uncontrolled", "warm_page_cache_uncontrolled"],
    )
    manifest["variables"].update(engine=ENGINE, concurrency=2)
    manifest["controls"].update(rss_sampling_interval_s=0.95, rss_method="proc worker RSS sum")
    write(cfg.manifest, manifest)
    fp = m4.build_fingerprint(cfg, CrispAsrEngine(binary=binary, model_path=model), **meta)
    fp["engine"].update(id=ENGINE, process_mode="two isolated HTTP processes")
    fp.update(
        host_id=digest(fp["host"])[:16],
        harness=sha256_file(Path(__file__)),
        adapter=sha256_file(ROOT / "src/voxmancer/engines/resident.py"),
        sources=digest(
            {
                str(p.relative_to(ROOT / "src")): sha256_file(p)
                for p in (ROOT / "src/voxmancer").rglob("*.py")
            }
        ),
    )
    write(out / "fingerprint.json", fp)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = concurrency.RunConfig(audio=clip, levels=[1, 2, 4], port=port)
    env = {
        "PYTHONPATH": str(ROOT / "src"),
        "VOXMANCER_ENGINE": ENGINE,
        "VOXMANCER_HOST": "127.0.0.1",
        "VOXMANCER_DATA_DIR": str(work / "api"),
        "VOXMANCER_PORT": str(port),
        "VOXMANCER_TEST_MODE": "true",
        "VOXMANCER_CRISPASR_BIN": str(binary),
        "VOXMANCER_CRISPASR_MODEL": str(model),
        "VOXMANCER_CRISPASR_SHA256": sha256_file(binary),
        "VOXMANCER_CRISPASR_IDLE_TIMEOUT_S": str(300 if via_api else IDLE),
        "VOXMANCER_CRISPASR_MAX_CONCURRENCY": "2",
        "VOXMANCER_MAX_CONCURRENT_INFERENCE": "2",
        "VOXMANCER_MAX_CONCURRENT_JOBS": "2",
        "VOXMANCER_CRISPASR_THREADS": "4",
        "VOXMANCER_LOG_LEVEL": "error",
    }
    handle = concurrency.start_server(server, work, env)
    try:
        if not concurrency.wait_healthy(handle, port, 30):
            raise RuntimeError("startup failed")
        with httpx.Client(
            base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=60
        ) as client:
            if client.get("/ready").raise_for_status().json()["engines"][0]["id"] != ENGINE:
                raise RuntimeError("unexpected engine")
            if via_api:
                updated = client.put("/api/v1/settings/resident", json={"idle_timeout_s": IDLE})
                settings = updated.raise_for_status().json()
                if not settings["overridden"] or settings["idle_timeout_s"] != IDLE:
                    raise RuntimeError("failed to apply idle timeout")
            asyncio.run(exercise(handle.proc.pid, client, clip, live, out, cycles))
    except BaseException as exc:
        write(out / "failure.json", dict(error=type(exc).__name__))
        raise
    finally:
        remaining = _workers(handle.proc.pid)
        handle.stop(30)
        fp.update(
            loadavg_end=os.getloadavg(),
            survivors=sum(read_rss_bytes(i) is not None for i in remaining),
        )
        write(out / "fingerprint.json", fp)
    with sqlite3.connect(work / "api/voxmancer.db") as db:
        if fp["survivors"] or db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise RuntimeError("cleanup failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--validation", type=Path, required=True)
    parser.add_argument("--cycles", type=int, default=101)
    parser.add_argument("--via-api", action="store_true", help="set the idle timeout via HTTP")
    args = parser.parse_args()
    if args.cycles < 2:
        parser.error("at least two cycles are required for mixed load")
    for name in list(os.environ):
        if name.startswith(("VOXMANCER_", "CRISPASR_")):
            del os.environ[name]
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1"
    os.environ["OMP_NUM_THREADS"] = "4"
    os.environ.pop("OPENBLAS_NUM_THREADS", None)
    with tempfile.TemporaryDirectory() as temp:
        run(args.validation.resolve(), args.out, Path(temp), args.cycles, args.via_api)
