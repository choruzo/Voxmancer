"""Verify a built wheel in a clean virtual environment.

Usage:
    python tools/verify_wheel.py dist/voxmancer-0.1.0a0-py3-none-any.whl

Creates a throwaway venv, installs the wheel, migrates a temporary data
directory with the packaged Alembic scripts, starts the server with the fake
engine and checks that /health and the bundled SPA respond. Nothing is
published and no host service is touched.
"""

from __future__ import annotations

import argparse
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(command: list[str], *, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    print(f"$ {' '.join(command)}", flush=True)
    return subprocess.run(command, env=env, capture_output=True, text=True, check=True)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_health(port: int, timeout_s: float = 30.0) -> None:
    deadline = time.monotonic() + timeout_s
    url = f"http://127.0.0.1:{port}/health"
    last = ""
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, OSError) as exc:
            last = str(exc)
        time.sleep(0.2)
    raise SystemExit(f"server did not become healthy: {last}")


def get_text(url: str) -> str:
    with urllib.request.urlopen(url, timeout=5) as response:
        return response.read().decode("utf-8", errors="replace")


def stop(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=15)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    process.wait()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("wheel", type=Path)
    parser.add_argument("--keep", action="store_true", help="keep the temporary venv/data")
    args = parser.parse_args(argv)
    wheel = args.wheel.resolve()
    if not wheel.is_file():
        raise SystemExit(f"wheel not found: {wheel}")

    base = Path(tempfile.mkdtemp(prefix="voxmancer-wheelcheck-"))
    venv = base / "venv"
    data = base / "data"
    env = {key: value for key, value in os.environ.items() if not key.startswith("VOXMANCER_")}
    env.update(
        VOXMANCER_DATA_DIR=str(data),
        VOXMANCER_ENGINE="fake",
        VOXMANCER_ALLOW_FAKE_ENGINE="true",
        VOXMANCER_TEST_MODE="true",
        VOXMANCER_HOST="127.0.0.1",
        VOXMANCER_AUTH_REQUIRED="false",
    )
    python = venv / "bin" / "python"
    cli = venv / "bin" / "voxmancer"
    process: subprocess.Popen[bytes] | None = None
    try:
        run(["uv", "venv", str(venv)], env=env)
        run(["uv", "pip", "install", "--python", str(python), str(wheel)], env=env)
        for extra in ("silero", "diarization"):
            run(
                [
                    "uv",
                    "pip",
                    "install",
                    "--dry-run",
                    "--python",
                    str(python),
                    f"{wheel}[{extra}]",
                ],
                env=env,
            )

        version = run([str(cli), "--version"], env=env).stdout.strip()
        if not version.startswith("voxmancer 0.1.0a0"):
            raise SystemExit(f"unexpected version: {version!r}")
        print(f"version: {version}")

        run([str(cli), "db", "upgrade"], env=env)
        current = run([str(cli), "db", "current"], env=env)
        if "c4d8f1a2b3e5 (head)" not in (current.stdout + current.stderr):
            raise SystemExit(f"migration did not reach head: {current.stdout!r}")

        port = free_port()
        log = base / "server.log"
        with log.open("wb") as handle:
            process = subprocess.Popen(
                [str(cli), "serve", "--host", "127.0.0.1", "--port", str(port)],
                env=env,
                stdout=handle,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        wait_health(port)
        index = get_text(f"http://127.0.0.1:{port}/")
        if 'id="root"' not in index and '<div id="root">' not in index:
            raise SystemExit("the bundled SPA was not served at /")
        print("wheel verification OK: CLI, migrations and bundled SPA")
        return 0
    except subprocess.CalledProcessError as exc:
        sys.stderr.write(exc.stdout or "")
        sys.stderr.write(exc.stderr or "")
        return 1
    finally:
        if process is not None:
            stop(process)
        if args.keep:
            print(f"kept: {base}")
        else:
            shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
