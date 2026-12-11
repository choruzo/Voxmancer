#!/usr/bin/env python3
"""M4-E09 recovery scenario: crash, restart, WAL recovery and orphan cleanup.

This is deliberately separate from the 2 h soak. The soak measures a healthy
service under sustained load; this script measures what the protocol requires
after a failure:

1. start the API with a disposable data dir;
2. submit two jobs and wait until at least one is running;
3. SIGKILL the API process group (a crash, not a graceful stop);
4. terminate only processes that provably belong to this run (data-dir marker);
5. restart the API on the same data directory and wait for health;
6. verify the interrupted jobs reach a terminal state and that a new job
   completes;
7. run ``PRAGMA integrity_check`` and ``wal_checkpoint(TRUNCATE)`` on the
   database, and assert no residual inference processes remain.

Every observation is recorded in ``summary.json``; a failed check is reported,
never hidden. Exit code 0 means the scenario ran, 2 means a setup error.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

BENCH_DIR = Path(__file__).resolve().parent
REPO_ROOT = BENCH_DIR.parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(BENCH_DIR))

import concurrency as conc  # noqa: E402
import httpx  # noqa: E402
from soak import find_residual_processes, terminate_residual  # noqa: E402

from voxmancer.audio.probe import probe, sha256_file  # noqa: E402


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def wait_status(
    client: httpx.Client, job_id: str, wanted: set[str], timeout_s: float
) -> str | None:
    deadline = time.monotonic() + timeout_s
    last: str | None = None
    while time.monotonic() < deadline:
        try:
            payload = client.get(f"/api/v1/jobs/{job_id}").json()
        except (httpx.HTTPError, ValueError):
            time.sleep(0.1)
            continue
        last = str(payload.get("status"))
        if last in wanted:
            return last
        time.sleep(0.1)
    return last


def submit_job(client: httpx.Client, audio: Path, data: bytes) -> str:
    response = client.post(
        "/api/v1/jobs",
        files={"file": (audio.name, data, "audio/wav")},
        data={"language": "es", "word_timestamps": "true"},
    )
    response.raise_for_status()
    return str(response.json()["id"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M4-E09 crash/restart recovery")
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--port", type=int, default=8130)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--fake", action="store_true")
    args = parser.parse_args(argv)

    run_dir = args.out / args.run_id
    if run_dir.exists() and any(run_dir.iterdir()) and not args.force:
        raise SystemExit(f"run directory is not empty: {run_dir}")
    run_dir.mkdir(parents=True, exist_ok=True)
    if not args.fake and (args.binary is None or args.model is None):
        raise SystemExit("--binary and --model are required unless --fake")

    info = probe(args.audio)
    audio_bytes = args.audio.read_bytes()
    data_dir = Path(tempfile.mkdtemp(prefix="voxmancer-m4-recovery-"))
    environment = conc.build_server_env(
        data_dir=data_dir,
        host="127.0.0.1",
        port=args.port,
        level_max=2,
        fake=args.fake,
        binary=args.binary,
        model=args.model,
        threads=args.threads,
    )
    cfg = conc.RunConfig(audio=args.audio, levels=[1, 2])
    payload: dict[str, Any] = {
        "experiment_id": "M4-E09",
        "run_id": args.run_id,
        "scenario": "crash_restart_recovery",
        "fake": args.fake,
        "created_at": utc_now(),
        "audio": {
            "name": args.audio.name,
            "sha256": sha256_file(args.audio),
            "duration_s": info.duration_s,
        },
        "checks": {},
        "jobs": {},
        "orphans": {},
        "database": {},
        "residual_after": [],
    }
    (run_dir / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    base = f"http://127.0.0.1:{args.port}"
    handle = None
    try:
        handle = conc.start_server(cfg, data_dir, environment)
        if not conc.wait_healthy(handle, args.port, 60.0):
            raise SystemExit("server did not become healthy before crash: " + handle.log_tail())
        with httpx.Client(base_url=base, timeout=30.0, trust_env=False) as client:
            first = submit_job(client, args.audio, audio_bytes)
            second = submit_job(client, args.audio, audio_bytes)
            statuses = [
                wait_status(client, first, {"running", "preprocessing"}, 30.0),
                wait_status(client, second, {"running", "preprocessing"}, 30.0),
            ]
            payload["jobs"]["before_crash"] = {first: statuses[0], second: statuses[1]}
            time.sleep(0.3)
        # Crash the whole process group, not just the parent.
        if handle.proc.poll() is None:
            os.killpg(handle.proc.pid, signal.SIGKILL)
        handle.proc.wait(timeout=10)
        handle.stop(5.0)
        handle = None
        orphans = find_residual_processes(str(data_dir))
        payload["orphans"]["found"] = len(orphans)
        payload["orphans"]["terminated"] = (
            terminate_residual(orphans) if orphans else {"sigterm": [], "sigkill": []}
        )
        time.sleep(1.0)
        payload["orphans"]["remaining"] = len(find_residual_processes(str(data_dir)))

        handle = conc.start_server(cfg, data_dir, environment)
        if not conc.wait_healthy(handle, args.port, 60.0):
            payload["checks"]["restart_healthy"] = False
            raise SystemExit("server did not become healthy after restart: " + handle.log_tail())
        payload["checks"]["restart_healthy"] = True
        with httpx.Client(base_url=base, timeout=30.0, trust_env=False) as client:
            recovered: dict[str, str | None] = {}
            for job_id in (first, second):
                recovered[job_id] = wait_status(
                    client,
                    job_id,
                    {"completed", "failed", "cancelled"},
                    60.0,
                )
            payload["jobs"]["after_restart"] = recovered
            fresh = submit_job(client, args.audio, audio_bytes)
            payload["jobs"]["fresh"] = wait_status(
                client, fresh, {"completed", "failed", "cancelled"}, 120.0
            )
        payload["checks"]["recovered_terminal"] = all(
            status in {"completed", "failed", "cancelled"} for status in recovered.values()
        )
        payload["checks"]["fresh_job_terminal"] = payload["jobs"]["fresh"] in {
            "completed",
            "failed",
            "cancelled",
        }
        payload["checks"]["fresh_job_completed"] = payload["jobs"]["fresh"] == "completed"
    finally:
        if handle is not None:
            handle.stop(20.0)

    db_path = data_dir / "voxmancer.db"
    database: dict[str, Any] = {"available": db_path.is_file()}
    if db_path.is_file():
        try:
            connection = sqlite3.connect(db_path)
            try:
                integrity = connection.execute("PRAGMA integrity_check").fetchone()
                database["integrity"] = str(integrity[0]) if integrity else None
                connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                connection.close()
        except sqlite3.Error as exc:
            database["error"] = f"{type(exc).__name__}: {exc}"
        database["db_bytes"] = db_path.stat().st_size
        wal = data_dir / "voxmancer.db-wal"
        database["wal_bytes_after_checkpoint"] = wal.stat().st_size if wal.exists() else 0
    payload["database"] = database
    payload["checks"]["integrity_ok"] = database.get("integrity") == "ok"
    payload["checks"]["wal_after_checkpoint_bounded"] = (
        database.get("wal_bytes_after_checkpoint") is not None
        and database["wal_bytes_after_checkpoint"] <= 4 * 1024 * 1024
    )
    payload["residual_after"] = find_residual_processes(str(data_dir))
    payload["checks"]["no_residual_processes"] = not payload["residual_after"]
    payload["passed"] = all(bool(value) for value in payload["checks"].values())
    (run_dir / "summary.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({"passed": payload["passed"], "checks": payload["checks"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
