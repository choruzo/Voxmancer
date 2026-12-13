"""Run inside the final image against the Docker fixtures target (FR-02)."""

import subprocess
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

from voxmancer.audio.extract import extract_pcm
from voxmancer.audio.probe import probe
from voxmancer.models import InvalidAudioError


def main() -> None:
    protocols = subprocess.check_output(["ffmpeg", "-hide_banner", "-protocols"], text=True)
    enabled = {line.strip() for line in protocols.splitlines() if line.startswith("  ")}
    assert enabled == {"file", "pipe"}, protocols
    for executable in ("ffmpeg", "ffprobe"):
        libraries = subprocess.check_output(["ldd", f"/usr/local/bin/{executable}"], text=True)
        for forbidden in ("libxml2", "libmbedcrypto", "librist", "not found"):
            assert forbidden not in libraries, forbidden

    with TemporaryDirectory() as tmp:
        output = Path(tmp) / "normalized.wav"
        for ext in ("wav", "mp3", "flac", "ogg", "m4a", "mp4", "webm"):
            source = Path("/fixtures") / f"tone.{ext}"
            assert abs(probe(source).duration_s - 2) < 0.1, ext
            extract_pcm(source, output)
            with wave.open(str(output)) as audio:
                assert audio.getparams()[:3] == (1, 2, 16000), ext
                assert abs(audio.getnframes() - 32000) < 1600, ext
                assert any(audio.readframes(32000)), ext
            print(f"{ext}: OK")

        broken = Path(tmp) / "broken.mp4"
        broken.write_bytes(b"invalid")
        try:
            probe(broken)
        except InvalidAudioError:
            return
        raise AssertionError("invalid input accepted")


if __name__ == "__main__":
    main()
