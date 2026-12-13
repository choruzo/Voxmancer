"""ffprobe-backed inspection of audio inputs.

Only metadata is read; audio never leaves the machine. Callers validate the
reported stream before any decoding happens (see ``voxmancer.audio.extract``).
"""

from __future__ import annotations

import hashlib
import json
import math
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from voxmancer.models import InvalidAudioError

FFPROBE_TIMEOUT_S = 30.0
_HASH_CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True)
class AudioInfo:
    duration_s: float
    sample_rate: int
    channels: int
    codec_name: str
    format_name: str
    size_bytes: int


def probe(path: Path, *, timeout_s: float = FFPROBE_TIMEOUT_S) -> AudioInfo:
    """Inspect ``path`` with ffprobe and describe its first audio stream.

    Raises ``InvalidAudioError`` when ffprobe fails, times out, reports no audio
    stream, or the duration cannot be established.
    """
    command = [
        "ffprobe",
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise InvalidAudioError("audio probe timed out") from exc
    except OSError as exc:
        raise InvalidAudioError("audio probe could not run") from exc

    if completed.returncode != 0:
        raise InvalidAudioError("audio file could not be probed")

    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise InvalidAudioError("audio probe returned unreadable metadata") from exc
    if not isinstance(payload, dict):
        raise InvalidAudioError("audio probe returned unreadable metadata")

    stream = _first_audio_stream(payload)
    if stream is None:
        raise InvalidAudioError("file contains no audio stream")

    return AudioInfo(
        duration_s=_duration(payload, stream),
        sample_rate=_positive_int(stream, "sample_rate"),
        channels=_positive_int(stream, "channels"),
        codec_name=_text_field(stream, "codec_name"),
        format_name=_format_name(payload),
        size_bytes=_size_bytes(payload, path),
    )


def transcription_duration_s(path: Path, *, normalized_pcm: bool) -> float:
    """Inspect generated PCM locally, keeping ffprobe for all external inputs."""
    if not normalized_pcm:
        return probe(path).duration_s
    try:
        with wave.open(str(path), "rb") as wav:
            frames = wav.getnframes()
            if (
                wav.getnchannels() != 1
                or wav.getsampwidth() != 2
                or wav.getframerate() != 16_000
                or frames <= 0
            ):
                raise InvalidAudioError("invalid normalized audio format")
            # A header alone can claim more samples than were actually written.
            wav.setpos(frames - 1)
            if len(wav.readframes(1)) != 2:
                raise InvalidAudioError("truncated normalized audio")
            # Match ffprobe's integer microseconds (nearest, ties up).
            return ((frames * 1_000_000 + 8_000) // 16_000) / 1_000_000
    except (OSError, EOFError, wave.Error) as exc:
        raise InvalidAudioError("cannot read normalized audio") from exc


def sha256_file(path: Path) -> str:
    """Return the SHA-256 of ``path``, reading it in fixed-size chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_HASH_CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _first_audio_stream(payload: dict[str, Any]) -> dict[str, Any] | None:
    streams = payload.get("streams")
    if not isinstance(streams, list):
        return None
    for candidate in streams:
        if isinstance(candidate, dict) and candidate.get("codec_type") == "audio":
            return candidate
    return None


def _duration(payload: dict[str, Any], stream: dict[str, Any]) -> float:
    raw: Any = None
    format_info = payload.get("format")
    if isinstance(format_info, dict):
        raw = format_info.get("duration")
    if raw is None or raw == "N/A":
        raw = stream.get("duration")
    try:
        duration = float(raw)
    except (TypeError, ValueError) as exc:
        raise InvalidAudioError("audio duration is unknown") from exc
    if not math.isfinite(duration) or duration <= 0:
        raise InvalidAudioError("audio duration must be a positive finite number")
    return duration


def _positive_int(stream: dict[str, Any], key: str) -> int:
    raw = stream.get(key)
    if not isinstance(raw, (str, int, float)):
        raise InvalidAudioError(f"audio stream is missing {key}")
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise InvalidAudioError(f"audio stream is missing {key}") from exc
    if value <= 0:
        raise InvalidAudioError(f"audio stream has an invalid {key}")
    return value


def _text_field(stream: dict[str, Any], key: str) -> str:
    value = stream.get(key)
    if isinstance(value, str) and value:
        return value
    return "unknown"


def _format_name(payload: dict[str, Any]) -> str:
    format_info = payload.get("format")
    if isinstance(format_info, dict):
        value = format_info.get("format_name")
        if isinstance(value, str) and value:
            return value
    return "unknown"


def _size_bytes(payload: dict[str, Any], path: Path) -> int:
    raw: Any = None
    format_info = payload.get("format")
    if isinstance(format_info, dict):
        raw = format_info.get("size")
    try:
        size = int(raw)
    except (TypeError, ValueError):
        try:
            size = path.stat().st_size
        except OSError as exc:
            raise InvalidAudioError("audio file size is unknown") from exc
    if size < 0:
        raise InvalidAudioError("audio file size is unknown")
    return size
