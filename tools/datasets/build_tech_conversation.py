#!/usr/bin/env python3
"""Build a real Spanish technical-conversation set from an authorized podcast.

Why this exists
---------------
The natural technical set used by M4-A is 60 short *read* sentences from Common
Voice. Q-14 also asks for real technical **conversation**. A public, openly
licensed source was found: *Bricolabs Podcast* episode #07, "Especial tecnología
LoRa y LoRaWAN con Alex TC" (2019-08-04), released under CC BY-SA 4.0.

What this tool does
-------------------
- downloads the episode once (or uses ``--audio``) and records its SHA-256;
- cuts short excerpts with ffmpeg, transcodes to 16 kHz mono WAV and hashes them;
- drafts a reference with the local CrispASR model;
- writes a JSONL manifest that is explicit about what is *not* validated.

The references are **model drafts**, not human transcripts. Every row carries
``reference_status = "pending_human_validation_model_draft"`` and must go through
``tools/datasets/review_natural_tech.py`` before it can be used as gold. Do not
use this set for quality claims before that review.

Licence and attribution
-----------------------
CC BY-SA 4.0. The manifest stores the source URL, episode, author/producer and
licence URL. Audio is kept outside the repository; only the manifest and hashes
are versioned. Check the licence before redistributing excerpts.

Usage::

    .venv/bin/python tools/datasets/build_tech_conversation.py \\
      --work-dir /tmp/opencode/voxmancer-m4/tech-conversation \\
      --manifest docs/benchmarks/m4/tech_conversation_manifest.jsonl \\
      --summary docs/benchmarks/m4/tech_conversation_summary.json \\
      --binary /path/crispasr --model /path/nano-q8_0.gguf \\
      --start-s 60 --end-s 1500 --stride-s 48 --max-clips 30
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

BENCH_DIR = Path(__file__).resolve().parents[1] / "bench"
REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(BENCH_DIR))

from voxmancer.audio.probe import probe, sha256_file  # noqa: E402
from voxmancer.engines.crispasr import CrispAsrEngine  # noqa: E402
from voxmancer.models import TranscriptionRequest  # noqa: E402

SOURCE_URL = (
    "https://archive.org/download/BricolabsPodcast/"
    "07%20-%20Especial%20tecnolog%C3%ADa%20LoRa%20y%20LoRaWAN%20con%20Alex.mp3"
)
SOURCE_PAGE = "https://archive.org/details/BricolabsPodcast"
LICENSE = "CC-BY-SA-4.0"
LICENSE_URL = "https://creativecommons.org/licenses/by-sa/4.0/"
ATTRIBUTION = (
    "Bricolabs Podcast #07, 'Especial tecnología LoRa y LoRaWAN con Alex TC' "
    "(2019-08-04). Hosts: @caligari_pub, @SantiRey_TICs, @pepdiz. Guest: Alex TC. "
    "Producer: Jorge Lama (@raivenra). CC BY-SA 4.0. Excerpts edited for length."
)
TERMS = (
    "LoRa",
    "LoRaWAN",
    "Things Network",
    "red",
    "redes",
    "sensor",
    "sensores",
    "antena",
    "batería",
    "microcontrolador",
    "datos",
    "frecuencia",
    "gateway",
    "nodo",
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, destination: Path, *, timeout_s: float = 300.0) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "voxmancer-bench/1.0"})
    with urllib.request.urlopen(request, timeout=timeout_s) as response:
        with destination.open("wb") as handle:
            shutil.copyfileobj(response, handle)


def cut_clip(source: Path, destination: Path, start_s: float, duration_s: float) -> None:
    command = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{start_s:.3f}",
        "-t",
        f"{duration_s:.3f}",
        "-i",
        str(source),
        "-ar",
        "16000",
        "-ac",
        "1",
        "-c:a",
        "pcm_s16le",
        str(destination),
        "-y",
    ]
    subprocess.run(command, check=True)


def _terms(text: str) -> list[str]:
    lowered = text.casefold()
    return [term for term in TERMS if term.casefold() in lowered]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a Spanish technical conversation set")
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    parser.add_argument("--audio", type=Path, default=None)
    parser.add_argument("--source-url", default=SOURCE_URL)
    parser.add_argument("--source-page", default=SOURCE_PAGE)
    parser.add_argument("--start-s", type=float, default=60.0)
    parser.add_argument("--end-s", type=float, default=1500.0)
    parser.add_argument("--stride-s", type=float, default=48.0)
    parser.add_argument("--clip-s", type=float, default=12.0)
    parser.add_argument("--max-clips", type=int, default=30)
    parser.add_argument("--binary", type=Path, default=None)
    parser.add_argument("--model", type=Path, default=None)
    parser.add_argument("--language", default="es")
    parser.add_argument("--model-label", default="nano")
    parser.add_argument("--quant", default="q8_0")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)

    if args.binary is None or args.model is None:
        parser.error("--binary and --model are required to draft references")
    if args.clip_s <= 0 or args.stride_s <= 0 or args.end_s <= args.start_s:
        parser.error("invalid clip/stride/window")

    args.work_dir.mkdir(parents=True, exist_ok=True)
    clips_dir = args.work_dir / "clips"
    clips_dir.mkdir(exist_ok=True)
    source = args.audio or (args.work_dir / "source.mp3")
    if args.audio is None:
        if args.force and source.exists():
            source.unlink()
        if not source.exists():
            print(f"[download] {args.source_url}", file=sys.stderr)
            download(args.source_url, source)
    source_sha = _sha256(source)
    print(f"[source] {source.name} sha256={source_sha[:16]}", file=sys.stderr)

    engine = CrispAsrEngine(
        binary=args.binary,
        model_path=args.model,
        model_id=args.model_label,
        threads=args.threads,
    )
    rows: list[dict[str, Any]] = []
    start = args.start_s
    index = 0
    while start + args.clip_s <= args.end_s and len(rows) < args.max_clips:
        index += 1
        clip_id = f"tech-conv-{index:04d}"
        destination = clips_dir / f"{clip_id}.wav"
        cut_clip(source, destination, start, args.clip_s)
        info = probe(destination)
        request = TranscriptionRequest(
            audio_path=destination,
            model=args.model_label,
            language=None if args.language == "auto" else args.language,
            transcript_mode="verbatim",
            word_timestamps=True,
        )
        try:
            result = engine.transcribe(request)
        except Exception as exc:  # noqa: BLE001 - skip and record, never abort the batch
            print(f"[skip] {clip_id} at {start:.1f}s: {type(exc).__name__}: {exc}", file=sys.stderr)
            destination.unlink(missing_ok=True)
            start += args.stride_s
            continue
        text = result.text.strip()
        words = text.split()
        if len(words) < 3:
            print(f"[skip] {clip_id} at {start:.1f}s: empty/short draft", file=sys.stderr)
            destination.unlink(missing_ok=True)
            start += args.stride_s
            continue
        row = {
            "clip_id": clip_id,
            "subset": "conversation",
            "source": "bricolabs-podcast",
            "source_page": args.source_page,
            "source_url": args.source_url,
            "source_sha256": source_sha,
            "episode": "Bricolabs Podcast #07 — LoRa y LoRaWAN",
            "episode_date": "2019-08-04",
            "clip_start_s": round(start, 3),
            "clip_duration_s": round(info.duration_s, 3),
            "license": LICENSE,
            "license_url": LICENSE_URL,
            "attribution": ATTRIBUTION,
            "audio_path": f"clips/{destination.name}",
            "audio_sha256": sha256_file(destination),
            "audio_bytes": destination.stat().st_size,
            "duration_s": round(info.duration_s, 3),
            "sample_rate_hz": info.sample_rate,
            "channels": info.channels,
            "codec": info.codec_name,
            "language": "es",
            "category": "networking",
            "terms": _terms(text),
            "reference": text,
            "reference_status": "pending_human_validation_model_draft",
            "draft_engine": engine.id,
            "draft_model": args.model_label,
            "draft_quant": args.quant,
            "notes": (
                "Reference is an ASR draft, not a human transcript. Review before "
                "using this clip as gold. Excerpt of a CC BY-SA 4.0 podcast."
            ),
        }
        rows.append(row)
        print(f"[clip] {clip_id} {start:.0f}s {len(words)} words: {text[:90]}", file=sys.stderr)
        start += args.stride_s

    args.manifest.parent.mkdir(parents=True, exist_ok=True)
    args.manifest.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )
    summary = {
        "generated_at": datetime.now(UTC).isoformat(),
        "source": {
            "page": args.source_page,
            "url": args.source_url,
            "sha256": source_sha,
            "episode": "Bricolabs Podcast #07 — LoRa y LoRaWAN",
            "license": LICENSE,
            "license_url": LICENSE_URL,
            "attribution": ATTRIBUTION,
        },
        "clips": len(rows),
        "total_duration_s": round(sum(row["duration_s"] for row in rows), 3),
        "categories": {"networking": len(rows)},
        "reference_status": "pending_human_validation_model_draft",
        "limitations": [
            "References are model drafts, not human transcripts.",
            "Excerpts are conversational and may contain crosstalk, laughter and music.",
            "Not gold: do not use for quality claims before human review.",
            "Audio stays outside the repository; only the manifest and hashes are versioned.",
        ],
    }
    args.summary.parent.mkdir(parents=True, exist_ok=True)
    args.summary.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({"clips": len(rows), "manifest": str(args.manifest)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
