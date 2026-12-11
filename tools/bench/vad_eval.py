#!/usr/bin/env python3
"""Compare the energy VAD with Silero VAD on a labeled real-speech mix.

The audio clips are not redistributed. The reference run used three Common Voice
17.0 `es` clips (6 s each) concatenated with 1 s of silence and a 0.5 s noise
burst; see docs/benchmarks/m5/vad_compare.json.

Silero is optional: the script only imports onnxruntime when --silero-model is
given, so the energy side runs with the project dependencies.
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

from voxmancer.live.pcm import SAMPLE_RATE, VAD_FRAME_BYTES, VAD_FRAME_SAMPLES  # noqa: E402
from voxmancer.live.vad import EnergyVad  # noqa: E402


def read_wav(path: Path) -> bytes:
    with wave.open(str(path), "rb") as handle:
        if handle.getnchannels() != 1 or handle.getsampwidth() != 2:
            raise SystemExit(f"{path}: expected mono 16-bit PCM")
        if handle.getframerate() != SAMPLE_RATE:
            raise SystemExit(f"{path}: expected {SAMPLE_RATE} Hz")
        return handle.readframes(handle.getnframes())


def build_mix(
    clips: list[bytes], silence_s: float = 1.0, noise_s: float = 0.5
) -> tuple[bytes, list[tuple[int, int]]]:
    silence = b"\x00\x00" * int(SAMPLE_RATE * silence_s)
    parts: list[bytes] = [silence]
    truth: list[tuple[int, int]] = []
    position = len(silence) // 2
    for index, clip in enumerate(clips):
        parts.append(clip)
        truth.append((position, position + len(clip) // 2))
        position += len(clip) // 2
        if index < len(clips) - 1:
            parts.append(silence)
            position += len(silence) // 2
    parts.append(silence)
    pcm = b"".join(parts)
    # A noise burst in the first silence must not be speech.
    import array

    samples = array.array("h")
    samples.frombytes(pcm)
    start = int(0.2 * SAMPLE_RATE)
    end = start + int(noise_s * SAMPLE_RATE)
    state = 123456789
    for index in range(start, min(end, len(samples))):
        state = (1103515245 * state + 12345) & 0x7FFFFFFF
        noise = ((state / 0x7FFFFFFF) - 0.5) * 0.1
        samples[index] = max(-32768, min(32767, int(samples[index] + noise * 32768)))
    return samples.tobytes(), truth


def energy_frames(pcm: bytes, threshold: float) -> list[bool]:
    vad = EnergyVad(threshold=threshold)
    return [
        vad.decide(pcm[offset : offset + VAD_FRAME_BYTES]).speech
        for offset in range(0, len(pcm) - VAD_FRAME_BYTES + 1, VAD_FRAME_BYTES)
    ]


def silero_frames(pcm: bytes, model: Path) -> list[bool]:
    try:
        import numpy as np
        import onnxruntime as ort
    except ImportError as exc:
        raise SystemExit(
            "Silero needs onnxruntime and numpy: pip install onnxruntime numpy"
        ) from exc
    session = ort.InferenceSession(str(model), providers=["CPUExecutionProvider"])
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    state = np.zeros((2, 1, 128), dtype=np.float32)
    context = np.zeros(64, dtype=np.float32)
    output: list[bool] = []
    for index in range(0, len(samples) - 512 + 1, 512):
        chunk = samples[index : index + 512]
        model_input = np.concatenate([context, chunk]).reshape(1, -1)
        result, state = session.run(
            None,
            {
                "input": model_input,
                "state": state,
                "sr": np.array(SAMPLE_RATE, dtype=np.int64),
            },
        )
        output.append(float(result[0, 0]) >= 0.5)
        context = chunk[-64:]
    return output


def score(
    prediction: list[bool], frame_samples: int, truth: list[tuple[int, int]], total: int
) -> dict[str, Any]:
    mask = [False] * total
    for start, end in truth:
        for index in range(
            start + int(0.05 * SAMPLE_RATE), max(start, end - int(0.05 * SAMPLE_RATE))
        ):
            mask[index] = True
    tp = fp = fn = 0
    for index, speech in enumerate(prediction):
        start = index * frame_samples
        end = min(total, start + frame_samples)
        for sample in range(start, end):
            if speech and mask[sample]:
                tp += 1
            elif speech and not mask[sample]:
                fp += 1
            elif not speech and mask[sample]:
                fn += 1
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "speech_fraction": round(sum(prediction) / len(prediction), 4) if prediction else 0.0,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clips", nargs="+", required=True, help="mono 16 kHz WAV clips")
    parser.add_argument("--silero-model", default=None, help="silero_vad.onnx (optional)")
    parser.add_argument("--out", default=None)
    args = parser.parse_args()
    clips = [read_wav(Path(path)) for path in args.clips]
    pcm, truth = build_mix(clips)
    duration = len(pcm) / (SAMPLE_RATE * 2)

    results: dict[str, Any] = {
        "duration_s": round(duration, 3),
        "truth": "speech intervals trimmed by 50 ms at each edge",
        "energy": {},
    }
    for threshold in (0.004, 0.006, 0.008, 0.012):
        started = time.perf_counter()
        prediction = energy_frames(pcm, threshold)
        elapsed = time.perf_counter() - started
        results["energy"][str(threshold)] = {
            "score": score(prediction, VAD_FRAME_SAMPLES, truth, len(pcm) // 2),
            "rtf_cpu": round(elapsed / duration, 5),
        }
    if args.silero_model:
        started = time.perf_counter()
        prediction = silero_frames(pcm, Path(args.silero_model))
        elapsed = time.perf_counter() - started
        results["silero"] = {
            "score": score(prediction, 512, truth, len(pcm) // 2),
            "rtf_cpu": round(elapsed / duration, 5),
        }
    payload = json.dumps(results, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
