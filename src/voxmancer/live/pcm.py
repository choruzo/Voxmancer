"""PCM helpers for the live protocol.

The wire format is deliberately small: mono, 16 kHz, signed 16-bit
little-endian. Every binary frame carries an 8-byte header with a sequence
number and flags, followed by an integer number of 20 ms VAD frames.
"""

from __future__ import annotations

import struct
import wave
from dataclasses import dataclass
from pathlib import Path

SAMPLE_RATE = 16_000
CHANNELS = 1
SAMPLE_WIDTH_BYTES = 2
VAD_FRAME_MS = 20
VAD_FRAME_SAMPLES = SAMPLE_RATE * VAD_FRAME_MS // 1000  # 320
VAD_FRAME_BYTES = VAD_FRAME_SAMPLES * SAMPLE_WIDTH_BYTES  # 640

FRAME_HEADER = struct.Struct("<II")
FLAG_DISCONTINUITY = 1
_KNOWN_FLAGS = FLAG_DISCONTINUITY


class PcmError(ValueError):
    """Raised when a binary frame does not follow the wire format."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class AudioFrame:
    sequence: int
    flags: int
    pcm: bytes

    @property
    def samples(self) -> int:
        return len(self.pcm) // SAMPLE_WIDTH_BYTES

    @property
    def duration_s(self) -> float:
        return self.samples / SAMPLE_RATE

    @property
    def discontinuity(self) -> bool:
        return bool(self.flags & FLAG_DISCONTINUITY)


def parse_frame(data: bytes, *, min_ms: int, max_ms: int) -> AudioFrame:
    if len(data) < FRAME_HEADER.size:
        raise PcmError("bad_message", "binary frame is shorter than its header")
    sequence, flags = FRAME_HEADER.unpack_from(data)
    if flags & ~_KNOWN_FLAGS:
        raise PcmError("bad_message", "binary frame has unknown flags")
    pcm = data[FRAME_HEADER.size :]
    if not pcm:
        raise PcmError("bad_message", "binary frame has no audio")
    if len(pcm) % SAMPLE_WIDTH_BYTES:
        raise PcmError("bad_message", "binary frame has an odd number of bytes")
    samples = len(pcm) // SAMPLE_WIDTH_BYTES
    if samples % VAD_FRAME_SAMPLES:
        raise PcmError("bad_message", "binary frame is not a multiple of 20 ms")
    duration_ms = samples * 1000 // SAMPLE_RATE
    if duration_ms < min_ms or duration_ms > max_ms:
        raise PcmError(
            "frame_too_large" if duration_ms > max_ms else "bad_message",
            f"binary frame is {duration_ms} ms; allowed {min_ms}-{max_ms} ms",
        )
    return AudioFrame(sequence=sequence, flags=flags, pcm=pcm)


def build_frame(sequence: int, pcm: bytes, flags: int = 0) -> bytes:
    if len(pcm) % VAD_FRAME_BYTES:
        raise ValueError("pcm must contain whole 20 ms frames")
    return FRAME_HEADER.pack(sequence, flags) + pcm


def write_wav(path: Path, pcm: bytes) -> None:
    """Write a normalized 16 kHz mono WAV with restrictive permissions."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(CHANNELS)
        handle.setsampwidth(SAMPLE_WIDTH_BYTES)
        handle.setframerate(SAMPLE_RATE)
        handle.writeframes(pcm)
    try:
        path.chmod(0o600)
    except OSError:
        pass


def pcm_duration_s(pcm: bytes) -> float:
    return (len(pcm) // SAMPLE_WIDTH_BYTES) / SAMPLE_RATE
