#!/usr/bin/env python3
"""Drive the live, diarization and simulated-LLM scenarios of the M7.7 soak.

The batch ASR load stays in ``soak.py``. This companion reads its
``results.jsonl`` and uses the same API to:

- replay a fixed WAV into Live at real time on a schedule;
- request one real sherpa-onnx diarization for a completed multi-speaker job;
- request one simulated LLM summary per interval.

Every scenario record is append-only JSONL, flushed to persistent storage.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

import httpx


def _read_new_results(path: Path, offset: int) -> tuple[list[dict[str, Any]], int]:
    if not path.is_file():
        return [], offset
    with path.open("r", encoding="utf-8") as handle:
        handle.seek(offset)
        lines = handle.readlines()
        offset = handle.tell()
    records: list[dict[str, Any]] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except ValueError:
            continue
    return records, offset


def _write(path: Path, payload: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as sink:
        sink.write(json.dumps(payload, ensure_ascii=False) + "\n")
        sink.flush()


async def _wait_job(client: httpx.AsyncClient, job_id: str, timeout_s: float = 900.0) -> str:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        response = await client.get(f"/api/v1/jobs/{job_id}")
        if response.status_code == 200:
            status = str(response.json().get("status"))
            if status in {"completed", "failed", "cancelled"}:
                return status
        await asyncio.sleep(2.0)
    return "timeout"


async def _wait_analysis(
    client: httpx.AsyncClient, analysis_id: str, timeout_s: float = 900.0
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        response = await client.get(f"/api/v1/analysis/{analysis_id}")
        if response.status_code == 200:
            last = response.json()
            if last.get("status") in {"succeeded", "failed", "cancelled"}:
                return last
        await asyncio.sleep(2.0)
    return last


async def _analysis(
    client: httpx.AsyncClient,
    out: Path,
    *,
    scenario: str,
    job_id: str,
    payload: dict[str, Any],
) -> None:
    started = time.perf_counter()
    record: dict[str, Any] = {
        "scenario": scenario,
        "job_id": job_id,
        "injected": False,
        "request": payload,
        "started_at_s": None,
    }
    try:
        response = await client.post(f"/api/v1/jobs/{job_id}/analysis", json=payload)
        record["http_status"] = response.status_code
        if response.status_code != 202:
            record["status"] = "failed"
            record["error"] = response.text[:500]
            _write(out, record)
            return
        body = response.json()
        record["analysis_id"] = body.get("id")
        record["started_at_s"] = round(time.perf_counter() - started, 3)
        result = await _wait_analysis(client, str(body["id"]))
        record["status"] = result.get("status")
        record["error_code"] = result.get("error_code")
        record["error_message"] = result.get("error_message")
        record["result"] = result.get("result")
        record["wall_s"] = round(time.perf_counter() - started, 3)
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        record["status"] = "failed"
        record["error"] = f"{type(exc).__name__}: {exc}"
    _write(out, record)


async def _live(
    *,
    base_url: str,
    wav: Path,
    out: Path,
    run_id: str,
    timeout_s: float,
    engine: str,
    model: str,
    language: str,
) -> None:
    started = time.perf_counter()
    output = out / "live"
    output.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable,
        str(Path(__file__).with_name("live_replay.py")),
        "--base-url",
        base_url,
        "--wav",
        str(wav),
        "--engine",
        engine,
        "--model",
        model,
        "--language",
        language,
        "--no-partials",
        "--timeout",
        str(timeout_s),
        "--out",
        str(output),
        "--run-id",
        run_id,
    ]
    process = await asyncio.create_subprocess_exec(
        *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    stdout, stderr = await process.communicate()
    summary_path = output / run_id / "summary.json"
    summary: dict[str, Any] | None = None
    if summary_path.is_file():
        try:
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        except ValueError:
            summary = None
    record = {
        "scenario": "live",
        "injected": False,
        "run_id": run_id,
        "exit_code": process.returncode,
        "wall_s": round(time.perf_counter() - started, 3),
        "summary": summary,
        "stderr_tail": stderr.decode("utf-8", errors="replace")[-1000:],
        "stdout_tail": stdout.decode("utf-8", errors="replace")[-1000:],
    }
    _write(out / "scenarios.jsonl", record)


async def run(args: argparse.Namespace) -> int:
    args.out.mkdir(parents=True, exist_ok=True)
    scenarios = args.out / "scenarios.jsonl"
    started = time.perf_counter()
    end = started + args.duration_s
    seen: set[str] = set()
    offset = 0
    diar_done = False
    last_llm = -1e9
    live_index = 0
    next_live = started + args.live_start_s
    diar_sources: list[dict[str, Any]] = []
    llm_sources: list[dict[str, Any]] = []
    async with httpx.AsyncClient(base_url=args.base_url, timeout=30.0, trust_env=False) as client:
        while time.perf_counter() < end:
            records, offset = _read_new_results(args.results, offset)
            for record in records:
                job_id = record.get("job_id")
                if not job_id or job_id in seen or record.get("status") != "completed":
                    continue
                seen.add(job_id)
                if args.diar_audio_name in str(record.get("audio_name", "")):
                    diar_sources.append(record)
                else:
                    llm_sources.append(record)

            now = time.perf_counter()
            if not diar_done and diar_sources:
                source = diar_sources[0]
                status = await _wait_job(client, str(source["job_id"]))
                if status == "completed":
                    await _analysis(
                        client,
                        scenarios,
                        scenario="diarization",
                        job_id=str(source["job_id"]),
                        payload={
                            "kind": "diarization",
                            "num_speakers": args.diar_speakers,
                            "priority": 0,
                        },
                    )
                    diar_done = True

            if llm_sources and now - last_llm >= args.llm_every_s:
                source = llm_sources[-1]
                status = await _wait_job(client, str(source["job_id"]))
                if status == "completed":
                    await _analysis(
                        client,
                        scenarios,
                        scenario="llm",
                        job_id=str(source["job_id"]),
                        payload={"kind": "llm", "profile": "summary", "priority": 0},
                    )
                    last_llm = now

            if now >= next_live and now < end - args.live_timeout_s:
                live_index += 1
                await _live(
                    base_url=args.base_url,
                    wav=args.live_wav,
                    out=args.out,
                    run_id=f"live-{live_index:02d}",
                    timeout_s=args.live_timeout_s,
                    engine=args.engine,
                    model=args.model,
                    language=args.language,
                )
                next_live = time.perf_counter() + args.live_every_s

            await asyncio.sleep(5.0)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--duration-s", type=float, required=True)
    parser.add_argument("--live-wav", type=Path, required=True)
    parser.add_argument("--live-every-s", type=float, default=1200.0)
    parser.add_argument("--live-start-s", type=float, default=120.0)
    parser.add_argument("--live-timeout-s", type=float, default=180.0)
    parser.add_argument("--llm-every-s", type=float, default=900.0)
    parser.add_argument("--diar-audio-name", default="es-diar-060s.wav")
    parser.add_argument("--diar-speakers", type=int, default=2)
    parser.add_argument("--engine", default="crispasr-cli")
    parser.add_argument("--model", default="nano")
    parser.add_argument("--language", default="es")
    return asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
