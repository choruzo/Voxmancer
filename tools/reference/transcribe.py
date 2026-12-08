#!/usr/bin/env python3
"""Reference transcription with the official Transformers implementation.

Runs in its own environment (torch + transformers + torchaudio) and prints the
same normalized JSON shape as the CrispASR adapter. It is a validation tool,
not the production path.

Example:
  python tools/reference/transcribe.py \
    --model CohereLabs/cohere-transcribe-2.0-nano \
    --audio clip.wav --language es --out result.json
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


def probe_duration(path: Path) -> float:
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "csv=p=0",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return float(proc.stdout.strip())


def group_words(words: list[dict], max_gap_s: float = 1.5, max_span_s: float = 12.0) -> list[dict]:
    segments: list[dict] = []
    current: list[dict] = []
    started: float | None = None
    previous_end: float | None = None

    def flush() -> None:
        nonlocal current, started
        if not current:
            return
        segments.append(
            {
                "index": len(segments),
                "start": round(current[0]["start"], 3),
                "end": round(current[-1]["end"], 3),
                "text": " ".join(w["text"] for w in current),
                "words": current,
            }
        )
        current = []
        started = None

    for word in words:
        if started is None:
            started = word["start"]
        if previous_end is not None and (
            word["start"] - previous_end > max_gap_s or word["end"] - started > max_span_s
        ):
            flush()
            started = word["start"]
        current.append(word)
        previous_end = word["end"]
    flush()
    return segments


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="CohereLabs/cohere-transcribe-2.0-nano")
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--language", default="es")
    parser.add_argument("--mode", default="verbatim", choices=["verbatim", "clean"])
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--no-timestamps", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    try:
        import torch
        from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor
    except ImportError as exc:
        print(
            "error: install torch, torchaudio and transformers>=5.27.0 in this environment",
            file=sys.stderr,
        )
        raise SystemExit(2) from exc

    from transformers import __version__ as transformers_version

    audio = str(args.audio)
    language = None if args.language == "auto" else args.language
    dtype = torch.float32

    processor = AutoProcessor.from_pretrained(args.model)
    model = AutoModelForSpeechSeq2Seq.from_pretrained(args.model, dtype=dtype)
    model.to(args.device).eval()

    inputs = processor.apply_transcription_request(
        audio, language=language, transcript_mode=args.mode
    ).to(model.device, dtype=model.dtype)

    with torch.inference_mode():
        if args.no_timestamps:
            outputs = model.generate(**inputs)
        else:
            try:
                outputs = model.generate(**inputs, return_alignment_logits=True)
            except (AttributeError, ValueError, RuntimeError) as exc:
                print(f"warning: word timestamps unavailable: {exc}", file=sys.stderr)
                outputs = model.generate(**inputs)

    transcripts = processor.decode(
        outputs.sequences, skip_special_tokens=True, audio_chunk_index=inputs["audio_chunk_index"]
    )
    text = transcripts[0] if transcripts else ""

    words: list[dict] = []
    resolution: int | None = None
    if not args.no_timestamps and getattr(outputs, "alignment_logits", None) is not None:
        aligned = processor.align_word_timestamps(
            transcripts,
            outputs.alignment_logits,
            inputs["attention_mask"],
            language=language,
            audio_chunk_index=inputs["audio_chunk_index"],
        )
        first = aligned[0] if isinstance(aligned, list) else aligned
        for chunk in first.get("chunks", []):
            start, end = chunk["timestamp"]
            words.append({"text": chunk["text"], "start": round(start, 3), "end": round(end, 3)})
        resolution = 10

    segments = (
        group_words(words)
        if words
        else [
            {"index": 0, "start": 0.0, "end": probe_duration(args.audio), "text": text, "words": []}
        ]
    )
    payload = {
        "schema_version": "1",
        "text": text,
        "language": {"requested": args.language, "detected": None},
        "duration_s": round(probe_duration(args.audio), 3),
        "segments": segments,
        "word_timestamps": {
            "supported": resolution is not None,
            "resolution_ms": resolution,
            "source": "boundary_head" if resolution == 10 else None,
        },
        "engine": {
            "id": "transformers-reference",
            "version": transformers_version,
            "model": args.model,
            "device": args.device,
        },
        "warnings": [],
    }
    output = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        args.out.write_text(output, encoding="utf-8")
    else:
        sys.stdout.write(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
