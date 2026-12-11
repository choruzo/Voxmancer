#!/usr/bin/env python3
"""Compare VAD/segmenter output on the same 10-minute audio.

This is the offline part of the VAD comparison: segments, detected speech
duration, coverage of full-file word timestamps, candidate false positives and
VAD/segmenter CPU cost. The full-file transcript is a consistency reference,
not ground truth; no audio or text is written to the output.

Usage:
  tools/bench/compare_vad_10min.py --wav clip.wav --full-json full.json \
    --silero-model /local/silero_vad.onnx \
    --out docs/benchmarks/m5/vad-10min-20261211.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import wave
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from voxmancer.live.pcm import SAMPLE_RATE, VAD_FRAME_BYTES  # noqa: E402
from voxmancer.live.segmenter import (  # noqa: E402
    SegmentAudio,
    SegmentClosed,
    Segmenter,
    SegmenterConfig,
)
from voxmancer.live.vad import EnergyVad, SileroVad, Vad  # noqa: E402


def read_wav(path: Path) -> bytes:
    with wave.open(str(path), "rb") as handle:
        if handle.getnchannels() != 1 or handle.getsampwidth() != 2:
            raise SystemExit(f"{path}: expected mono 16-bit PCM")
        if handle.getframerate() != SAMPLE_RATE:
            raise SystemExit(f"{path}: expected {SAMPLE_RATE} Hz")
        return handle.readframes(handle.getnframes())


def segments(pcm: bytes, vad: Vad) -> tuple[list[SegmentAudio], float]:
    segmenter = Segmenter(
        config=SegmenterConfig(
            frame_ms=20,
            pre_roll_ms=300,
            post_roll_ms=300,
            min_speech_ms=120,
            min_silence_ms=500,
            max_segment_s=25.0,
        ),
        vad=vad,
    )
    out: list[SegmentAudio] = []
    started = time.perf_counter()
    for offset in range(0, len(pcm) - VAD_FRAME_BYTES + 1, VAD_FRAME_BYTES):
        for event in segmenter.feed(pcm[offset : offset + VAD_FRAME_BYTES]):
            if isinstance(event, SegmentClosed):
                out.append(event.audio)
    for event in segmenter.flush():
        if isinstance(event, SegmentClosed):
            out.append(event.audio)
    return out, time.perf_counter() - started


def covered_seconds(intervals: list[tuple[float, float]], words: list[dict[str, Any]]) -> float:
    total = 0.0
    for word in words:
        start = float(word["start"])
        end = float(word["end"])
        for left, right in intervals:
            total += max(0.0, min(end, right) - max(start, left))
    return total


def false_positive_seconds(
    intervals: list[tuple[float, float]], words: list[dict[str, Any]]
) -> float:
    total = 0.0
    for left, right in intervals:
        covered = 0.0
        for word in words:
            start = float(word["start"])
            end = float(word["end"])
            covered += max(0.0, min(right, end) - max(left, start))
        total += max(0.0, (right - left) - covered)
    return total


def word_list(full: dict[str, Any]) -> list[dict[str, Any]]:
    words: list[dict[str, Any]] = []
    for segment in full.get("segments", []):
        words.extend(segment.get("words", []))
    return words


def evaluate(name: str, pcm: bytes, vad: Vad, words: list[dict[str, Any]]) -> dict[str, Any]:
    found, elapsed = segments(pcm, vad)
    duration = len(pcm) / (SAMPLE_RATE * 2)
    intervals = [(item.start_s, item.end_s) for item in found]
    speech = sum(item.duration_s for item in found)
    word_seconds = sum(max(0.0, float(w["end"]) - float(w["start"])) for w in words)
    covered = covered_seconds(intervals, words)
    return {
        "vad": name,
        "segments": len(found),
        "speech_s": round(speech, 3),
        "speech_fraction": round(speech / duration, 4) if duration else None,
        "word_s": round(word_seconds, 3),
        "word_coverage_ratio": round(covered / word_seconds, 4) if word_seconds else None,
        "word_omission_seconds": round(max(0.0, word_seconds - covered), 3),
        "candidate_false_positive_s": round(false_positive_seconds(intervals, words), 3),
        "short_segments": sum(1 for item in found if item.duration_s < 0.5),
        "vad_cpu_s": round(elapsed, 4),
        "vad_rtf_cpu": round(elapsed / duration, 6) if duration else None,
        "first_segment_s": round(intervals[0][0], 3) if intervals else None,
        "last_segment_s": round(intervals[-1][1], 3) if intervals else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wav", type=Path, required=True)
    parser.add_argument("--full-json", type=Path, required=True)
    parser.add_argument("--silero-model", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    pcm = read_wav(args.wav)
    words = word_list(json.loads(args.full_json.read_text(encoding="utf-8")))
    results: dict[str, Any] = {
        "duration_s": round(len(pcm) / (SAMPLE_RATE * 2), 3),
        "reference": "full-file word timestamps; consistency only, not ground truth",
        "runs": [
            evaluate(
                "energy",
                pcm,
                EnergyVad(threshold=0.006, noise_floor=0.0025, noise_ratio=3.0),
                words,
            )
        ],
    }
    if args.silero_model is not None:
        results["runs"].append(evaluate("silero", pcm, SileroVad(args.silero_model), words))
    text = json.dumps(results, ensure_ascii=False, indent=2) + "\n"
    if args.out is not None:
        args.out.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
