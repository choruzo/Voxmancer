#!/usr/bin/env python3
"""Replay a WAV into Voxmancer Live at real time.

This is the reproducible harness for M5: it authenticates over REST, opens the
WebSocket, sends 16 kHz PCM frames with the protocol header, and records the
latency of partial and final results. It never uses a private key in a URL.

Example (fake engine, CI):

    python tools/bench/live_replay.py \
        --base-url http://127.0.0.1:8080 \
        --wav clip.wav --out benchmarks/m5/replay-fake

Example (real engine, local):

    python tools/bench/live_replay.py --base-url http://127.0.0.1:8080 \
        --wav /tmp/opencode/voxmancer-m4/natural-tech/clips/tech-nat-0001.wav \
        --run-id replay-20261211 --out benchmarks/m5
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import statistics
import sys
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import websockets
from websockets.exceptions import ConnectionClosed

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from voxmancer.live.pcm import SAMPLE_RATE, build_frame  # noqa: E402


@dataclass
class ReplayResult:
    run_id: str
    wav: str
    duration_s: float
    frames_sent: int
    frames_received: int
    finals: list[dict[str, Any]] = field(default_factory=list)
    partials: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)
    stats: list[dict[str, Any]] = field(default_factory=list)
    final_latencies_s: list[float] = field(default_factory=list)
    partial_latencies_s: list[float] = field(default_factory=list)
    ready_s: float | None = None
    completed_s: float | None = None
    text: str = ""
    rtf_sustained: float | None = None
    wall_s: float = 0.0
    complete: bool | None = None
    segments_sha256: str | None = None

    def summary(self) -> dict[str, Any]:
        def percentile(values: list[float], fraction: float) -> float | None:
            if not values:
                return None
            ordered = sorted(values)
            index = min(len(ordered) - 1, max(0, round(fraction * (len(ordered) - 1))))
            return round(ordered[index], 4)

        return {
            "run_id": self.run_id,
            "wav": Path(self.wav).name,
            "audio_duration_s": round(self.duration_s, 3),
            "wall_s": round(self.wall_s, 3),
            "frames_sent": self.frames_sent,
            "frames_received": self.frames_received,
            "finals": self.finals,
            "partials": self.partials,
            "warnings": self.warnings,
            "errors": self.errors,
            "text": self.text,
            "ready_s": self.ready_s,
            "completed_s": self.completed_s,
            "rtf_sustained": self.rtf_sustained,
            "final_latency_s": {
                "n": len(self.final_latencies_s),
                "median": round(statistics.median(self.final_latencies_s), 4)
                if self.final_latencies_s
                else None,
                "p95": percentile(self.final_latencies_s, 0.95),
                "max": round(max(self.final_latencies_s), 4) if self.final_latencies_s else None,
            },
            "first_partial_latency_s": self.partial_latencies_s[0]
            if self.partial_latencies_s
            else None,
            "stats": self.stats,
        }


def read_wav(path: Path) -> bytes:
    with wave.open(str(path), "rb") as handle:
        if handle.getnchannels() != 1 or handle.getsampwidth() != 2:
            raise SystemExit("the replay expects mono 16-bit PCM")
        if handle.getframerate() != SAMPLE_RATE:
            raise SystemExit(f"the replay expects {SAMPLE_RATE} Hz, got {handle.getframerate()}")
        return handle.readframes(handle.getnframes())


def split_frames(pcm: bytes, frame_ms: int) -> list[bytes]:
    frame_bytes = SAMPLE_RATE * frame_ms // 1000 * 2
    frames = [pcm[offset : offset + frame_bytes] for offset in range(0, len(pcm), frame_bytes)]
    if frames and len(frames[-1]) < frame_bytes:
        frames[-1] = frames[-1] + b"\x00" * (frame_bytes - len(frames[-1]))
    return [frame for frame in frames if frame]


async def run(args: argparse.Namespace) -> ReplayResult:
    pcm = read_wav(Path(args.wav))
    frames = split_frames(pcm, args.frame_ms)
    result = ReplayResult(
        run_id=args.run_id,
        wav=args.wav,
        duration_s=len(pcm) / (SAMPLE_RATE * 2),
        frames_sent=0,
        frames_received=0,
    )
    headers = {"Authorization": f"Bearer {args.api_key}"} if args.api_key else {}
    async with httpx.AsyncClient(base_url=args.base_url, timeout=10) as client:
        response = await client.post("/api/v1/live/tickets", headers=headers)
        response.raise_for_status()
        ticket = response.json()["ticket"]
        config = (await client.get("/api/v1/live/config", headers=headers)).json()

    base = args.base_url.replace("http://", "ws://").replace("https://", "wss://").rstrip("/")
    uri = f"{base}/api/v1/live"
    started = time.monotonic()
    completed = asyncio.Event()
    origin: float | None = None

    async with websockets.connect(uri, max_size=2**20) as socket:
        await socket.send(
            json.dumps(
                {
                    "type": "hello",
                    "protocol": config["protocol"],
                    "version": config["version"],
                    "ticket": ticket,
                    "config": {
                        "engine": args.engine or None,
                        "model": args.model,
                        "language": args.language,
                        "partials": not args.no_partials,
                        "frame_ms": args.frame_ms,
                    },
                }
            )
        )

        async def receive() -> None:
            nonlocal origin
            try:
                async for raw in socket:
                    now = time.monotonic()
                    if not isinstance(raw, str):
                        continue
                    event = json.loads(raw)
                    kind = event.get("type")
                    if kind == "ready":
                        result.ready_s = round(now - started, 4)
                    elif kind == "state":
                        pass
                    elif kind in {"partial", "final"}:
                        item = {
                            "segment_id": event["segment_id"],
                            "revision": event["revision"],
                            "text": event["text"],
                            "start_s": event["start_s"],
                            "end_s": event["end_s"],
                            "arrival_s": round(now - started, 4),
                        }
                        if kind == "partial":
                            result.partials.append(item)
                            if origin is not None:
                                result.partial_latencies_s.append(now - origin)
                        else:
                            result.finals.append(item)
                            if origin is not None:
                                # Map the event's audio clock to the wall time at
                                # which that audio was sent. With the default
                                # real-time factor this is just arrival - end.
                                sent_at = origin + float(event["end_s"]) / args.realtime_factor
                                result.final_latencies_s.append(max(0.0, now - sent_at))
                    elif kind == "warning":
                        result.warnings.append(event)
                    elif kind == "error":
                        result.errors.append(event)
                        if event.get("fatal"):
                            completed.set()
                    elif kind == "stats":
                        result.stats.append(event)
                        result.rtf_sustained = event.get("rtf_sustained")
                        result.frames_received = int(event.get("frames_received", 0))
                    elif kind == "completed":
                        result.text = event.get("text", "")
                        result.complete = event.get("complete")
                        segments = [item["segments"] for item in event.get("segments", [])]
                        result.segments_sha256 = hashlib.sha256(
                            json.dumps(segments, sort_keys=True).encode()
                        ).hexdigest()
                        result.completed_s = round(now - started, 4)
                        result.frames_received = int(
                            event.get("frames_received", result.frames_received)
                        )
                        completed.set()
            except ConnectionClosed:
                completed.set()

        receiver = asyncio.create_task(receive())
        # Wait for ready before sending audio; the first frame defines the clock.
        while result.ready_s is None and not receiver.done():
            await asyncio.sleep(0.01)
        origin = time.monotonic()
        interval = args.frame_ms / 1000 / args.realtime_factor
        for index, frame in enumerate(frames):
            if completed.is_set():
                break
            target = origin + index * interval
            delay = target - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            await socket.send(build_frame(index, frame))
            result.frames_sent += 1
        await socket.send(json.dumps({"type": "stop"}))
        try:
            await asyncio.wait_for(completed.wait(), timeout=args.timeout)
        except TimeoutError:
            result.errors.append(
                {"type": "error", "code": "replay_timeout", "message": "no completed event"}
            )
            await socket.close()
        await receiver
    result.wall_s = time.monotonic() - started
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--wav", required=True)
    parser.add_argument("--engine", default=None)
    parser.add_argument("--model", default="fake-model")
    parser.add_argument("--language", default="es")
    parser.add_argument("--api-key", default=None)
    parser.add_argument("--frame-ms", type=int, default=100)
    parser.add_argument("--realtime-factor", type=float, default=1.0)
    parser.add_argument("--no-partials", action="store_true")
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--out", default="benchmarks/m5")
    parser.add_argument("--run-id", default=None)
    args = parser.parse_args()
    if args.frame_ms < 20 or args.frame_ms > 200 or args.frame_ms % 20:
        parser.error("--frame-ms must be a multiple of 20 between 20 and 200")
    args.run_id = args.run_id or time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    result = asyncio.run(run(args))
    output = Path(args.out) / args.run_id
    output.mkdir(parents=True, exist_ok=True)
    summary = result.summary()
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 1 if result.errors and any(error.get("fatal") for error in result.errors) else 0


if __name__ == "__main__":
    raise SystemExit(main())
