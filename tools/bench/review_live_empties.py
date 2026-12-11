#!/usr/bin/env python3
"""Review live segments that the engine returned empty.

The script re-runs the same energy VAD/segmenter over the session WAV, maps the
segment IDs reported by Live, and records objective evidence: duration, RMS,
peak, full-file word coverage and a *candidate* category. It never decides the
human label, never modifies the completed_incomplete result and never copies
audio into the repository. Audio snippets are optional and stay in the path the
operator chooses.

Usage:
  tools/bench/review_live_empties.py \
    --wav /local/private/session.wav \
    --full-json /local/private/full.json \
    --ids 8,11,14,15,38,39,43,45 \
    --extract-dir /local/private/snippets \
    --out docs/benchmarks/m5/empty-segments-20261211.json
"""

from __future__ import annotations

import argparse
import array
import json
import math
import sys
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from voxmancer.live.pcm import SAMPLE_RATE, VAD_FRAME_BYTES, write_wav  # noqa: E402
from voxmancer.live.segmenter import (  # noqa: E402
    SegmentAudio,
    SegmentClosed,
    Segmenter,
    SegmenterConfig,
)
from voxmancer.live.vad import EnergyVad, SileroVad  # noqa: E402


@dataclass
class SegmentEvidence:
    segment_id: int
    start_s: float
    end_s: float
    duration_s: float
    rms: float
    peak: float
    dbfs: float
    full_words: int
    full_word_seconds: float
    full_coverage: float
    candidate: str


def read_wav(path: Path) -> bytes:
    with wave.open(str(path), "rb") as handle:
        if handle.getnchannels() != 1 or handle.getsampwidth() != 2:
            raise SystemExit(f"{path}: expected mono 16-bit PCM")
        if handle.getframerate() != SAMPLE_RATE:
            raise SystemExit(f"{path}: expected {SAMPLE_RATE} Hz")
        return handle.readframes(handle.getnframes())


def segment(pcm: bytes) -> list[SegmentAudio]:
    segmenter = Segmenter(
        config=SegmenterConfig(
            frame_ms=20,
            pre_roll_ms=300,
            post_roll_ms=300,
            min_speech_ms=120,
            min_silence_ms=500,
            max_segment_s=25.0,
        ),
        vad=EnergyVad(threshold=0.006, noise_floor=0.0025, noise_ratio=3.0),
    )
    out: list[SegmentAudio] = []
    for offset in range(0, len(pcm) - VAD_FRAME_BYTES + 1, VAD_FRAME_BYTES):
        for event in segmenter.feed(pcm[offset : offset + VAD_FRAME_BYTES]):
            if isinstance(event, SegmentClosed):
                out.append(event.audio)
    for event in segmenter.flush():
        if isinstance(event, SegmentClosed):
            out.append(event.audio)
    return out


def rms_peak(pcm: bytes) -> tuple[float, float]:
    samples = array.array("h")
    samples.frombytes(pcm)
    if sys.byteorder != "little":
        samples.byteswap()
    if not samples:
        return 0.0, 0.0
    energy = sum(int(sample) * int(sample) for sample in samples)
    peak = max(abs(int(sample)) for sample in samples) / 32768.0
    return math.sqrt(energy / len(samples)) / 32768.0, peak


def full_words(full: dict[str, Any]) -> list[dict[str, Any]]:
    words: list[dict[str, Any]] = []
    for segment_data in full.get("segments", []):
        words.extend(segment_data.get("words", []))
    return words


def candidate(
    *, rms: float, words: int, word_seconds: float, duration: float, full_coverage: float
) -> str:
    if words == 0 and rms < 0.001:
        return "silencio_probable"
    if words == 0:
        return "ruido_o_voz_de_fondo_probable"
    if full_coverage >= 0.5:
        return "voz_presente_en_archivo_completo"
    if word_seconds > 0:
        return "solapamiento_parcial_con_voz"
    return "fallo_de_segmentacion_o_respuesta_vacia"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wav", type=Path, required=True)
    parser.add_argument("--full-json", type=Path, required=True)
    parser.add_argument("--ids", required=True, help="comma-separated segment ids")
    parser.add_argument("--extract-dir", type=Path, default=None)
    parser.add_argument("--silero-model", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    ids = {int(value) for value in args.ids.split(",") if value.strip()}
    pcm = read_wav(args.wav)
    full = json.loads(args.full_json.read_text(encoding="utf-8"))
    words = full_words(full)
    segments = {audio.segment_id: audio for audio in segment(pcm)}
    if args.extract_dir is not None:
        args.extract_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    evidence: list[dict[str, Any]] = []
    for segment_id in sorted(ids):
        audio = segments.get(segment_id)
        if audio is None:
            evidence.append({"segment_id": segment_id, "found": False})
            continue
        rms, peak = rms_peak(audio.pcm)
        overlapping = [
            word for word in words if word["start"] < audio.end_s and word["end"] > audio.start_s
        ]
        word_seconds = sum(
            max(0.0, min(audio.end_s, word["end"]) - max(audio.start_s, word["start"]))
            for word in overlapping
        )
        coverage = word_seconds / audio.duration_s if audio.duration_s else 0.0
        silero_fraction = None
        if args.silero_model is not None:
            silero = SileroVad(args.silero_model)
            decisions = []
            for offset in range(0, len(audio.pcm) - VAD_FRAME_BYTES + 1, VAD_FRAME_BYTES):
                decisions.append(silero.decide(audio.pcm[offset : offset + VAD_FRAME_BYTES]))
            silero_fraction = (
                round(sum(1 for decision in decisions if decision.speech) / len(decisions), 3)
                if decisions
                else None
            )
        item = SegmentEvidence(
            segment_id=segment_id,
            start_s=round(audio.start_s, 3),
            end_s=round(audio.end_s, 3),
            duration_s=round(audio.duration_s, 3),
            rms=round(rms, 5),
            peak=round(peak, 4),
            dbfs=round(20 * math.log10(rms) if rms > 0 else -120.0, 1),
            full_words=len(overlapping),
            full_word_seconds=round(word_seconds, 3),
            full_coverage=round(coverage, 3),
            candidate=candidate(
                rms=rms,
                words=len(overlapping),
                word_seconds=word_seconds,
                duration=audio.duration_s,
                full_coverage=coverage,
            ),
        )
        evidence.append(
            {
                "segment_id": item.segment_id,
                "found": True,
                "start_s": item.start_s,
                "end_s": item.end_s,
                "duration_s": item.duration_s,
                "rms": item.rms,
                "peak": item.peak,
                "dbfs": item.dbfs,
                "full_words_overlapping": item.full_words,
                "full_word_seconds": item.full_word_seconds,
                "full_coverage_ratio": item.full_coverage,
                "candidate": item.candidate,
                "silero_speech_fraction": silero_fraction,
                "human_label": None,
                "note": (
                    "Etiqueta candidata automática; no reclasifica el segmento. "
                    "La revisión humana debe escuchar el fragmento y elegir "
                    "silencio/ruido/voz de fondo/conversación cruzada/voz omitida/"
                    "fallo de segmentación/respuesta vacía del modelo."
                ),
            }
        )
        if args.extract_dir is not None:
            write_wav(args.extract_dir / f"empty-{segment_id:04d}.wav", audio.pcm)

    payload = {
        "source": "live empty-segment review",
        "audio": "<private-local-audio>",
        "note": (
            "Evidencia objetiva; no se publica audio ni transcripción. "
            "No se modifica completed_incomplete."
        ),
        "segments": evidence,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if args.out is not None:
        args.out.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
