"""ADR 0015: observe resident RSS at rest with pooled or short HTTP connections."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

import m4
from procmon import mem_available_bytes
from resident_probe import ResidentProbe
from run import cpu_model, mem_total_gib
from short_latency import MODEL, digest, verified, worker_memory, write

from voxmancer.audio.probe import probe, sha256_file
from voxmancer.models import TranscriptionRequest
from voxmancer.settings import Settings


def observe(worker: int) -> dict[str, Any]:
    root = Path("/proc") / str(worker)
    return {
        **worker_memory(worker, os.getpid()),
        "threads": len(list((root / "task").iterdir())),
        "file_descriptors": len(list((root / "fd").iterdir())),
        "available_bytes": mem_available_bytes(),
    }


def run(validation: Path, out: Path, host_id: str, work: Path) -> None:
    binary = verified(validation / "engines/crispasr-linux-x86_64/crispasr", "crispasr-0.8.57")
    model = verified(validation / "models/asr/cohere-transcribe-2-nano-q4_k.gguf", MODEL + "-q4_k")
    audio = validation / "fixtures/es-005s.wav"
    if probe(audio).duration_s != 5:
        raise ValueError("expected the 5 s M7 fixture")
    cfg = Settings(
        test_mode=True,
        data_dir=work,
        crispasr_threads=4,
        crispasr_bin=binary,
        crispasr_model=model,
        crispasr_sha256=sha256_file(binary),
    )
    out.mkdir(exist_ok=False, parents=True)
    windows = 5
    calls = 10
    warmups = 3
    pause = 2
    modes = ["pooled", "close"]
    plan = {
        "experiment_id": "resident-memory",
        "host_id": host_id,
        "created_at": m4._utc_iso(),
        "audio_sha256": sha256_file(audio),
        "duration_s": 5,
        "fixture": "M7 TTS",
        "connections": modes,
        "windows": windows,
        "requests_per_window": calls,
        "idle_s": pause,
        "warmups_per_process": warmups,
        "workers": 1,
        "min_available_mib": 1024,
        "page_cache_controlled": False,
        "hypothesis": "Resident memory at rest stabilizes across repeated requests",
    }
    write(out / "manifest.json", plan)
    fp = {
        "host_id": host_id,
        "cpu": cpu_model(),
        "ram_gib": mem_total_gib(),
        "engine_version": ResidentProbe(cfg).version(),
        "threads": cfg.crispasr_threads,
        "binary_sha256": cfg.crispasr_sha256,
        "model_sha256": sha256_file(model),
        "omp_threads": os.getenv("OMP_NUM_THREADS"),
        "loadavg_start": os.getloadavg(),
        "scripts": {
            name: sha256_file(Path(__file__).with_name(name))
            for name in ("resident_memory.py", "resident_probe.py")
        },
    }
    write(out / "fingerprint.json", fp)
    request = TranscriptionRequest(audio, MODEL, language="es", normalized_pcm=True)
    reference = None
    with (out / "results.jsonl").open("x") as stream:
        for mode in modes:
            engine = ResidentProbe(cfg)
            try:
                for _ in range(warmups):
                    result = engine.transcribe(request)
                    output = digest([s.to_dict() for s in result.segments])
                    if reference is None:
                        reference = output
                    if not result.text or output != reference:
                        raise ValueError("warmup mismatch")
                worker = engine.proc
                assert worker is not None and engine.client is not None
                if mode == "close":
                    engine.client.headers["Connection"] = "close"
                for window in range(windows + 1):
                    for _ in range(calls if window else 0):
                        if (mem_available_bytes() or 0) < 1024**3:
                            raise RuntimeError("memory floor reached")
                        result = engine.transcribe(request)
                        if digest([s.to_dict() for s in result.segments]) != reference:
                            raise ValueError("output mismatch")
                    time.sleep(pause)
                    if engine.proc is not worker or worker.poll() is not None:
                        raise RuntimeError("lost resident worker")
                    row = {
                        "connections": mode,
                        "window": window,
                        "requests": calls * window,
                        "output_sha256": reference,
                        **observe(worker.pid),
                    }
                    print(json.dumps(row), file=stream, flush=True)
                    print(mode, window, row["worker_rss_bytes"], flush=True)
            finally:
                engine.close()
    fp["loadavg_end"] = os.getloadavg()
    write(out / "fingerprint.json", fp)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validation", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--host-id", required=True)
    args = parser.parse_args()
    os.environ["OMP_NUM_THREADS"] = "4"
    os.environ.pop("CRISPASR_GGUF_REPACK", None)
    os.environ.pop("OPENBLAS_NUM_THREADS", None)
    with tempfile.TemporaryDirectory() as tmp:
        run(args.validation.resolve(), args.out, args.host_id, Path(tmp))
