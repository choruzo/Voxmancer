"""Decode any supported input to 16-bit PCM WAV.

The output is the contract the engines rely on: mono/16 kHz by default. Decoding
is done by an ffmpeg subprocess with an argument list, never through a shell.
"""

from __future__ import annotations

from pathlib import Path
from threading import Event

from voxmancer.audio.probe import AudioInfo
from voxmancer.models import InvalidAudioError
from voxmancer.proc import ProcessCancelled, ProcessTimeout, run_controlled

_WAV_HEADER_BYTES = 44


class ExtractionCancelled(InvalidAudioError):
    code = "engine_cancelled"


def extract_pcm(
    src: Path,
    dst: Path,
    *,
    sample_rate: int = 16000,
    channels: int = 1,
    timeout_s: float = 600.0,
    cancel_event: Event | None = None,
) -> Path:
    """Decode ``src`` to a PCM WAV at ``dst`` and return ``dst``.

    Raises ``InvalidAudioError`` when ffmpeg fails or times out, and
    ``ExtractionCancelled`` when the caller set ``cancel_event``. A failed or
    cancelled extraction removes a partial ``dst``; callers must treat ``dst``
    as a scratch path.
    """
    if sample_rate <= 0 or channels <= 0:
        raise InvalidAudioError("sample rate and channel count must be positive")

    command = [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(src),
        "-vn",
        "-ac",
        str(channels),
        "-ar",
        str(sample_rate),
        "-c:a",
        "pcm_s16le",
        "-f",
        "wav",
        str(dst),
    ]
    try:
        try:
            returncode = run_controlled(
                command,
                cancel_event=cancel_event,
                timeout_s=timeout_s,
            )
        except ProcessCancelled as exc:
            raise ExtractionCancelled("audio extraction cancelled") from exc
        except ProcessTimeout as exc:
            raise InvalidAudioError("audio extraction timed out") from exc
        except OSError as exc:
            raise InvalidAudioError("audio extraction could not run") from exc

        if returncode != 0:
            raise InvalidAudioError("audio could not be decoded")
        if not dst.exists():
            raise InvalidAudioError("audio extraction produced no output")
        if dst.stat().st_size <= _WAV_HEADER_BYTES:
            raise InvalidAudioError("audio extraction produced an empty stream")
        return dst
    except InvalidAudioError:
        dst.unlink(missing_ok=True)
        raise


def enforce_limits(
    path: Path,
    info: AudioInfo,
    *,
    max_bytes: int,
    max_duration_s: float,
) -> None:
    """Reject files that exceed the configured size or duration limits.

    The on-disk size is cross-checked against the probed metadata so a small
    container that hides a larger payload is still rejected.
    """
    size_bytes = info.size_bytes
    if path.exists():
        size_bytes = max(size_bytes, path.stat().st_size)
    if size_bytes > max_bytes:
        raise InvalidAudioError(f"file size {size_bytes} bytes exceeds limit of {max_bytes} bytes")
    if info.duration_s > max_duration_s:
        raise InvalidAudioError(
            f"duration {info.duration_s:.3f}s exceeds limit of {max_duration_s:g}s"
        )
