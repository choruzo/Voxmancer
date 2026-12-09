"""M1 command line interface.

Only the PoC commands exist: ``transcribe`` and ``engines``. The HTTP API
arrives in M2.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from voxmancer.config import CrispAsrSettings
from voxmancer.engines.crispasr import CrispAsrEngine
from voxmancer.export.writers import to_json, to_markdown, to_srt, to_txt, to_vtt
from voxmancer.models import TranscriptionRequest, VoxmancerError
from voxmancer.transcripts.validate import validate_result

FORMATS = {
    "json": to_json,
    "txt": to_txt,
    "srt": to_srt,
    "vtt": to_vtt,
    "md": to_markdown,
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="voxmancer", description="Voxmancer M1 PoC")
    sub = parser.add_subparsers(dest="command", required=True)

    transcribe = sub.add_parser("transcribe", help="transcribe one local file")
    transcribe.add_argument("--engine", default="crispasr", choices=["crispasr"])
    transcribe.add_argument("--binary", type=Path, help="path to the crispasr binary")
    transcribe.add_argument("--model", type=Path, help="path to the GGUF model")
    transcribe.add_argument("--model-id", default=None, help="logical model id")
    transcribe.add_argument("--audio", type=Path, required=True)
    transcribe.add_argument("--language", default="es", help="ISO-639-1 code or 'auto'")
    transcribe.add_argument("--mode", default="verbatim", choices=["verbatim", "clean"])
    transcribe.add_argument("--format", default="json", choices=sorted(FORMATS))
    transcribe.add_argument("--out", type=Path, help="output file (default: stdout)")
    transcribe.add_argument("--threads", type=int, default=None)
    transcribe.add_argument("--beam-size", type=int, default=None)
    transcribe.add_argument("--no-word-timestamps", action="store_true")

    sub.add_parser("engines", help="print engine capabilities as JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.command == "engines":
        try:
            settings = CrispAsrSettings.from_env()
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        engine = _engine(settings, settings.binary, settings.model_path, None, settings.threads)
        print(json.dumps({"engines": [_capabilities(engine)]}, ensure_ascii=False, indent=2))
        return 0

    env_settings: CrispAsrSettings | None
    try:
        env_settings = CrispAsrSettings.from_env()
    except ValueError:
        env_settings = None

    binary = args.binary or (env_settings.binary if env_settings else None)
    model = args.model or (env_settings.model_path if env_settings else None)
    if binary is None or model is None:
        print(
            "error: pass --binary and --model, or set VOXMANCER_CRISPASR_BIN "
            "and VOXMANCER_CRISPASR_MODEL",
            file=sys.stderr,
        )
        return 2

    engine = _engine(
        env_settings,
        binary,
        model,
        args.model_id,
        args.threads if args.threads is not None else (env_settings.threads if env_settings else 4),
    )
    request = TranscriptionRequest(
        audio_path=args.audio,
        model=engine.model_id,
        language=None if args.language == "auto" else args.language,
        transcript_mode=args.mode,
        word_timestamps=not args.no_word_timestamps,
        beam_size=args.beam_size,
    )

    started = time.perf_counter()
    try:
        result = engine.transcribe(request)
        validate_result(result)
    except VoxmancerError as exc:
        print(f"error [{exc.code}]: {exc.message}", file=sys.stderr)
        return 4 if exc.code == "invalid_result" else 3

    elapsed = time.perf_counter() - started
    payload = FORMATS[args.format](result)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(payload, encoding="utf-8")
    else:
        sys.stdout.write(payload)

    words = sum(len(segment.words) for segment in result.segments)
    rtf = elapsed / result.duration_s if result.duration_s else 0.0
    print(
        f"engine={result.engine.id} version={result.engine.version} "
        f"model={result.engine.model} audio={result.duration_s:.2f}s "
        f"elapsed={elapsed:.2f}s rtf={rtf:.3f} segments={len(result.segments)} "
        f"words={words}",
        file=sys.stderr,
    )
    return 0


def _engine(
    settings: CrispAsrSettings | None,
    binary: Path,
    model: Path,
    model_id: str | None,
    threads: int,
) -> CrispAsrEngine:
    return CrispAsrEngine(
        binary=binary,
        model_path=model,
        model_id=model_id or (settings.model_id if settings else "cohere-transcribe-2.0-nano"),
        threads=threads,
        timeout_s=settings.timeout_s if settings else 3600.0,
    )


def _capabilities(engine: CrispAsrEngine) -> dict[str, object]:
    caps = engine.capabilities
    return {
        "id": caps.id,
        "models": list(caps.models),
        "languages": list(caps.languages),
        "transcript_modes": list(caps.transcript_modes),
        "segment_timestamps": caps.segment_timestamps,
        "word_timestamps": caps.word_timestamps,
        "word_resolution_ms": caps.word_resolution_ms,
        "native_streaming": caps.native_streaming,
        "max_concurrency": caps.max_concurrency,
        "device": caps.device,
        "version": engine.version(),
    }


if __name__ == "__main__":
    raise SystemExit(main())
