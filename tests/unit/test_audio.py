"""Tests for the audio probe/extract pipeline.

These run the real system ffmpeg/ffprobe on tiny synthetic tones; every test
that spawns a subprocess is marked ``integration``.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import wave
from pathlib import Path

import pytest

from voxmancer.audio import AudioInfo, enforce_limits, extract_pcm, probe, sha256_file
from voxmancer.models import InvalidAudioError

requires_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg and ffprobe are required",
)

TONE_DURATION_S = 0.5
TONE_RATE_HZ = 440


@pytest.fixture()
def tone_wav(tmp_path: Path) -> Path:
    """A 0.5 s, 16 kHz, mono, 440 Hz WAV generated with ffmpeg."""
    dst = tmp_path / "tone.wav"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={TONE_RATE_HZ}:duration={TONE_DURATION_S}:sample_rate=16000",
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(dst),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    return dst


@pytest.mark.integration
@requires_ffmpeg
def test_probe_reports_tone_metadata(tone_wav: Path) -> None:
    info = probe(tone_wav)

    assert info.sample_rate == 16000
    assert info.channels == 1
    assert info.duration_s == pytest.approx(TONE_DURATION_S, abs=0.01)
    assert info.codec_name == "pcm_s16le"
    assert "wav" in info.format_name
    assert info.size_bytes == tone_wav.stat().st_size


@pytest.mark.integration
@requires_ffmpeg
def test_extract_pcm_normalises_to_16k_mono(tone_wav: Path, tmp_path: Path) -> None:
    dst = tmp_path / "out.wav"

    returned = extract_pcm(tone_wav, dst)

    assert returned == dst
    assert dst.stat().st_size > 44
    with wave.open(str(dst), "rb") as handle:
        assert handle.getframerate() == 16000
        assert handle.getnchannels() == 1
        assert handle.getsampwidth() == 2
        duration = handle.getnframes() / handle.getframerate()
    assert duration == pytest.approx(TONE_DURATION_S, abs=0.05)
    assert probe(dst).channels == 1


@pytest.mark.integration
@requires_ffmpeg
def test_extract_pcm_rejects_non_audio(tmp_path: Path) -> None:
    bogus = tmp_path / "bogus.wav"
    bogus.write_bytes(b"this is definitely not audio" * 4)

    with pytest.raises(InvalidAudioError):
        extract_pcm(bogus, tmp_path / "out.wav")


@pytest.mark.integration
@requires_ffmpeg
def test_probe_rejects_non_audio(tmp_path: Path) -> None:
    bogus = tmp_path / "bogus.wav"
    bogus.write_bytes(b"this is definitely not audio" * 4)

    with pytest.raises(InvalidAudioError):
        probe(bogus)


def test_sha256_file_matches_hashlib(tmp_path: Path) -> None:
    payload = b"voxmancer" * 100_000
    target = tmp_path / "blob.bin"
    target.write_bytes(payload)

    assert sha256_file(target) == hashlib.sha256(payload).hexdigest()


def _info(*, duration_s: float, size_bytes: int) -> AudioInfo:
    return AudioInfo(
        duration_s=duration_s,
        sample_rate=16000,
        channels=1,
        codec_name="pcm_s16le",
        format_name="wav",
        size_bytes=size_bytes,
    )


def test_enforce_limits_accepts_files_within_limits(tmp_path: Path) -> None:
    target = tmp_path / "ok.wav"
    target.write_bytes(b"\x00" * 10)
    info = _info(duration_s=1.0, size_bytes=10)

    enforce_limits(target, info, max_bytes=100, max_duration_s=10.0)


def test_enforce_limits_rejects_oversized_file(tmp_path: Path) -> None:
    target = tmp_path / "big.wav"
    target.write_bytes(b"\x00" * 10)
    info = _info(duration_s=1.0, size_bytes=10)

    with pytest.raises(InvalidAudioError, match="size"):
        enforce_limits(target, info, max_bytes=5, max_duration_s=10.0)


def test_enforce_limits_rejects_long_duration(tmp_path: Path) -> None:
    target = tmp_path / "long.wav"
    target.write_bytes(b"\x00" * 10)
    info = _info(duration_s=4.0, size_bytes=10)

    with pytest.raises(InvalidAudioError, match="duration"):
        enforce_limits(target, info, max_bytes=100, max_duration_s=3.0)


def _pcm(path: Path, *, frames: int = 16001, rate: int = 16000) -> Path:
    with wave.open(str(path), "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(rate)
        target.writeframes(b"\x00\x00" * frames)
    return path


@pytest.mark.integration
@requires_ffmpeg
@pytest.mark.parametrize("count", [16000, 16001, 16003])
def test_internal_pcm_matches_ffprobe_duration(tmp_path: Path, count: int) -> None:
    """FR-03: preserve fractional durations, including half-microsecond ties."""
    from voxmancer.audio.probe import transcription_duration_s

    path = _pcm(tmp_path / "internal.wav", frames=count)
    assert transcription_duration_s(path, normalized_pcm=True) == probe(path).duration_s


def test_only_internal_pcm_skips_ffprobe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-03, NFR-13: a WAV extension or header alone cannot bypass ffprobe."""
    from voxmancer.audio.probe import transcription_duration_s

    path = _pcm(tmp_path / "input.wav", frames=16000)
    monkeypatch.setenv("PATH", "")
    with pytest.raises(InvalidAudioError, match="probe"):
        transcription_duration_s(path, normalized_pcm=False)
    assert transcription_duration_s(path, normalized_pcm=True) == 1.0


@pytest.mark.parametrize("kind", ["invalid", "empty", "wrong_rate", "truncated"])
def test_unusable_internal_wav_is_rejected(tmp_path: Path, kind: str) -> None:
    from voxmancer.audio.probe import transcription_duration_s

    path = _pcm(
        tmp_path / "internal.wav",
        frames=0 if kind == "empty" else 16000,
        rate=8000 if kind == "wrong_rate" else 16000,
    )
    if kind == "invalid":
        path.write_bytes(b"bad")
    if kind == "truncated":
        path.write_bytes(path.read_bytes()[:-1])
    with pytest.raises(InvalidAudioError):
        transcription_duration_s(path, normalized_pcm=True)
