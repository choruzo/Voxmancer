"""Interleave two Docker images on synthetic media and local CrispASR (FR-02)."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
import wave
from pathlib import Path


def measure(source: Path, threads: int) -> None:
    from voxmancer.audio.extract import extract_pcm
    from voxmancer.audio.probe import probe
    from voxmancer.engines.crispasr import CrispAsrEngine
    from voxmancer.models import TranscriptionRequest

    dst = Path("/tmp/pcm.wav")
    start = time.perf_counter()
    probe(source)
    extract_pcm(source, dst)
    prepared = time.perf_counter()
    text = ""
    if threads:
        engine = CrispAsrEngine(
            binary=Path("/engine/crispasr"), model_path=Path("/model.gguf"), threads=threads
        )
        result = engine.transcribe(
            TranscriptionRequest(audio_path=dst, model=engine.model_id, language="es")
        )
        text = result.text
        if not text.strip():
            raise ValueError("empty transcription")
    finish = time.perf_counter()
    with wave.open(str(dst)) as f:
        pcm = f.readframes(f.getnframes())
        duration = f.getnframes() / f.getframerate()
    print(
        json.dumps(
            dict(
                prep_s=prepared - start,
                wall_s=finish - start,
                duration_s=duration,
                pcm=hashlib.sha256(pcm).hexdigest(),
                text=hashlib.sha256(text.encode()).hexdigest(),
            )
        )
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline")
    parser.add_argument("candidate")
    parser.add_argument("fixtures", type=Path)
    parser.add_argument("validation", type=Path)
    args = parser.parse_args()
    root = args.validation.resolve()
    mounts = {
        Path(__file__).resolve(): "/worker.py",
        args.fixtures.resolve(): "/fixtures",
        root / "engines/crispasr-linux-x86_64": "/engine",
        root / "models/asr/cohere-transcribe-2-nano-q4_k.gguf": "/model.gguf",
    }
    images = [
        subprocess.check_output(
            ["docker", "image", "inspect", "--format", "{{.Id}}", name], text=True
        ).strip()
        for name in (args.baseline, args.candidate)
    ]
    cases = [
        (args.fixtures / f"tone.{ext}", 0)
        for ext in ("flac", "m4a", "mp3", "mp4", "ogg", "wav", "webm")
    ]
    cases += [(args.fixtures / "es-005s.wav", n) for n in (4, 8, 12)]
    cases += [(args.fixtures / "es-030s.wav", 4)]
    if images[0] == images[1]:
        parser.error("comparison requires two different image IDs")
    for clip, threads in cases:
        expected = None
        for i in range(-3, 9):
            for image in images:
                cmd = [
                    "docker",
                    "run",
                    "--rm",
                    "--network",
                    "none",
                    "--read-only",
                    "--tmpfs",
                    "/tmp",
                    "--user",
                    f"{os.getuid()}:{os.getgid()}",
                    "--cap-drop",
                    "ALL",
                    "-e",
                    f"OMP_NUM_THREADS={threads or 4}",
                ]
                for src, dst in mounts.items():
                    cmd.extend(["--mount", f"type=bind,src={src},dst={dst},readonly"])
                cmd.extend(
                    [
                        "--entrypoint",
                        "python",
                        image,
                        "/worker.py",
                        "--worker",
                        f"/fixtures/{clip.name}",
                        str(threads),
                    ]
                )
                row = dict(
                    image=image,
                    clip=clip.name,
                    threads=threads,
                    iteration=i,
                    run_kind="cold",
                    input_sha256=hashlib.sha256(clip.read_bytes()).hexdigest(),
                )
                try:
                    row.update(json.loads(subprocess.check_output(cmd, text=True)))
                except subprocess.CalledProcessError as exc:
                    print(json.dumps(dict(row, error=exc.returncode)), flush=True)
                    raise
                print(json.dumps(row), flush=True)
                observed = (row["pcm"], row["text"])
                if expected is not None and observed != expected:
                    raise ValueError(f"output mismatch for {clip.name}")
                expected = observed


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        measure(Path(sys.argv[2]), int(sys.argv[3]))
    else:
        main()
