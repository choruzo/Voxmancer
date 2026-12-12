"""Command line interface.

``transcribe`` and ``engines`` cover the M1 PoC; ``keys``, ``serve`` and ``db``
cover the API lifecycle, including migrations from a clean wheel install.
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


def _package_version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("voxmancer")
    except PackageNotFoundError:  # running from a source checkout
        return "0.0.0+source"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="voxmancer", description="Voxmancer speech-to-text")
    parser.add_argument("--version", action="version", version=f"%(prog)s {_package_version()}")
    sub = parser.add_subparsers(dest="command", required=True)

    transcribe = sub.add_parser("transcribe", help="transcribe one local file")
    transcribe.add_argument("--engine", default="crispasr", choices=["crispasr"])
    transcribe.add_argument("--binary", type=Path, help="path to the crispasr binary")
    transcribe.add_argument("--model", type=Path, help="path to the GGUF model")
    transcribe.add_argument(
        "--binary-sha256", default=None, help="expected SHA-256 of the crispasr binary"
    )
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

    keys = sub.add_parser("keys", help="manage API keys")
    keys_sub = keys.add_subparsers(dest="keys_command", required=True)
    key_create = keys_sub.add_parser("create", help="create an API key (shown once)")
    key_create.add_argument("--name", required=True)
    key_create.add_argument("--scopes", default="read,write")

    serve = sub.add_parser("serve", help="run the HTTP API")
    serve.add_argument("--host", default=None)
    serve.add_argument("--port", type=int, default=None)

    db = sub.add_parser("db", help="database migration commands")
    db_sub = db.add_subparsers(dest="db_command", required=True)
    upgrade = db_sub.add_parser("upgrade", help="apply migrations (default: head)")
    upgrade.add_argument("revision", nargs="?", default="head")
    db_sub.add_parser("current", help="print the current schema revision")

    backup = sub.add_parser("backup", help="consistent backup and restore")
    backup_sub = backup.add_subparsers(dest="backup_command", required=True)
    backup_create = backup_sub.add_parser("create", help="create a stopped-service backup")
    backup_create.add_argument("--output", type=Path, required=True)
    backup_create.add_argument("--data-dir", type=Path, default=None)
    backup_create.add_argument(
        "--config", type=Path, default=None, help="optional env/config file to include"
    )
    backup_verify = backup_sub.add_parser("verify", help="verify an archive and its hashes")
    backup_verify.add_argument("archive", type=Path)
    backup_restore = backup_sub.add_parser("restore", help="restore into an empty directory")
    backup_restore.add_argument("archive", type=Path)
    backup_restore.add_argument("--target", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.command == "keys":
        return _keys_create(args.name, args.scopes)

    if args.command == "serve":
        return _serve(args.host, args.port)

    if args.command == "db":
        return _db_command(args)

    if args.command == "backup":
        return _backup_command(args)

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
        args.binary_sha256,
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
    binary_sha256: str | None = None,
) -> CrispAsrEngine:
    return CrispAsrEngine(
        binary=binary,
        model_path=model,
        binary_sha256=binary_sha256 or (settings.binary_sha256 if settings else None),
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


def _keys_create(name: str, scopes_raw: str) -> int:
    import asyncio
    import uuid

    from voxmancer.db import create_engine, create_sessionmaker, require_schema
    from voxmancer.models_db import ApiKey
    from voxmancer.security import generate_key, hash_key, parse_scopes
    from voxmancer.settings import Settings

    try:
        scopes = parse_scopes(scopes_raw)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    settings = Settings()
    settings.ensure_dirs()

    async def _run() -> str:
        engine = create_engine(settings)
        try:
            await require_schema(engine, settings)
            sessionmaker = create_sessionmaker(engine)
            full_key, prefix = generate_key()
            async with sessionmaker() as session:
                session.add(
                    ApiKey(
                        id=uuid.uuid4().hex,
                        name=name,
                        prefix=prefix,
                        key_hash=hash_key(full_key),
                        scopes=",".join(sorted(scopes)),
                    )
                )
                await session.commit()
            return full_key
        finally:
            await engine.dispose()

    try:
        full_key = asyncio.run(_run())
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(full_key)
    print("Store this key now; it will not be shown again.", file=sys.stderr)
    return 0


def _db_command(args: argparse.Namespace) -> int:
    from alembic import command

    from voxmancer.db import alembic_config
    from voxmancer.settings import Settings

    settings = Settings()
    settings.ensure_dirs()
    config = alembic_config(settings)
    try:
        if args.db_command == "upgrade":
            command.upgrade(config, args.revision)
        elif args.db_command == "current":
            command.current(config)
        else:  # pragma: no cover - argparse enforces the choices
            raise ValueError(f"unknown db command '{args.db_command}'")
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


def _backup_command(args: argparse.Namespace) -> int:
    from voxmancer.backup import (
        BackupError,
        create_backup,
        restore_backup,
        verify_backup,
    )
    from voxmancer.settings import Settings

    try:
        if args.backup_command == "create":
            data_dir = args.data_dir or Settings().data_dir
            report = create_backup(data_dir, args.output, config=args.config)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            print(
                "warning: the backup contains transcripts, audio and API key hashes; "
                "keep it private (mode 0600).",
                file=sys.stderr,
            )
        elif args.backup_command == "verify":
            report = verify_backup(args.archive)
            print(json.dumps(report, ensure_ascii=False, indent=2))
        elif args.backup_command == "restore":
            report = restore_backup(args.archive, args.target)
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:  # pragma: no cover - argparse enforces the choices
            raise ValueError(f"unknown backup command '{args.backup_command}'")
    except (BackupError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


def _serve(host: str | None, port: int | None) -> int:
    import uvicorn

    from voxmancer.api.app import create_app
    from voxmancer.settings import Settings

    settings = Settings()
    if host is not None:
        settings = settings.model_copy(update={"host": host})
    if port is not None:
        settings = settings.model_copy(update={"port": port})
    if not settings.auth_is_required:
        print("warning: authentication disabled (bound to loopback)", file=sys.stderr)
    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level,
        ws_max_size=settings.live_ws_max_message_bytes,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
