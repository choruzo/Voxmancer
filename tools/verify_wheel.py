"""Verify a built wheel in clean, isolated environments.

Usage:
    python tools/verify_wheel.py dist/voxmancer-0.1.0a0-py3-none-any.whl
    python tools/verify_wheel.py --python 3.11 --python 3.12 <wheel>
    python tools/verify_wheel.py --skip-extras <wheel>

Every command runs from a temporary directory outside the repository with
``PYTHONPATH``, ``PYTHONHOME`` and all ``VOXMANCER_*`` variables removed, so a
checkout cannot silently satisfy an import, a migration or a static asset.
The script proves where the code, the Alembic config and the SPA came from,
that an unmigrated or wrongly migrated database is refused, that a
production-shaped server answers liveness/readiness/auth, and (unless skipped)
that the optional extras really install and import in separate venvs.

It starts the synthetic engine only because no model is assumed; M7.2/M7.3
cover the real CrispASR transcription. Nothing is published.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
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
STRIPPED_VARIABLES = ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "VIRTUAL_ENV")
STRIPPED_PREFIXES = ("VOXMANCER_", "PIP_", "UV_PROJECT")
EXTRAS = {
    "silero": ("onnxruntime", "numpy"),
    "diarization": ("sherpa_onnx", "numpy"),
}


def clean_env(base: Path) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in STRIPPED_VARIABLES and not key.startswith(STRIPPED_PREFIXES)
    }
    temp = base / "tmp"
    temp.mkdir(exist_ok=True)
    env["TMPDIR"] = str(temp)
    env["TEMP"] = str(temp)
    env["TMP"] = str(temp)
    return env


def run(
    command: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    print(f"$ {' '.join(command)}", flush=True)
    return subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, check=check)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def request(url: str, *, token: str | None = None) -> tuple[int, bytes, str]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, response.read(), response.headers.get("content-type", "")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), exc.headers.get("content-type", "")


def wait_health(port: int, timeout_s: float = 45.0) -> None:
    deadline = time.monotonic() + timeout_s
    url = f"http://127.0.0.1:{port}/health"
    last = ""
    while time.monotonic() < deadline:
        try:
            status, _, _ = request(url)
            if status == 200:
                return
        except (urllib.error.URLError, OSError) as exc:
            last = str(exc)
        time.sleep(0.2)
    raise SystemExit(f"server did not become healthy: {last}")


def server_env(base: dict[str, str], **values: str) -> dict[str, str]:
    env = dict(base)
    env.update(values)
    return env


def start_server(
    cli: Path, *, work: Path, env: dict[str, str], port: int, log: Path
) -> subprocess.Popen[bytes]:
    handle = log.open("wb")
    process = subprocess.Popen(
        [str(cli), "serve", "--host", "127.0.0.1", "--port", str(port)],
        cwd=work,
        env=env,
        stdout=handle,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    handle.close()
    wait_health(port)
    return process


def stop(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=20)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    process.wait()


def expect_startup_failure(
    cli: Path, *, work: Path, env: dict[str, str], port: int, marker: str
) -> None:
    log = work / f"failed-{port}.log"
    handle = log.open("wb")
    process = subprocess.Popen(
        [str(cli), "serve", "--host", "127.0.0.1", "--port", str(port)],
        cwd=work,
        env=env,
        stdout=handle,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    handle.close()
    try:
        code = process.wait(timeout=45)
    except subprocess.TimeoutExpired:
        stop(process)
        raise SystemExit(f"server started despite an invalid schema ({log})") from None
    output = log.read_text(errors="replace")
    if code == 0:
        raise SystemExit(f"server exited 0 despite an invalid schema ({log})")
    if marker not in output:
        raise SystemExit(f"startup failure did not mention {marker!r}: {output[-2000:]}")


def package_provenance(python: Path, *, work: Path, env: dict[str, str]) -> dict[str, str]:
    code = (
        "import json;"
        "from importlib.resources import files;"
        "from pathlib import Path;"
        "import voxmancer;"
        "print(json.dumps({"
        "'package': str(Path(voxmancer.__file__).resolve().parent),"
        "'alembic': str(Path(str(files('voxmancer') / 'alembic.ini')).resolve()),"
        "'webdist': str(Path(str(files('voxmancer') / 'webdist')).resolve()),"
        "}))"
    )
    completed = run([str(python), "-c", code], cwd=work, env=env)
    return json.loads(completed.stdout.strip().splitlines()[-1])


def alembic_provenance(python: Path, *, work: Path, env: dict[str, str]) -> str:
    code = "from voxmancer.db import alembic_config;print(alembic_config().config_file_name)"
    completed = run([str(python), "-c", code], cwd=work, env=env)
    return completed.stdout.strip().splitlines()[-1]


def verify_assets(base_url: str, webdist: Path) -> None:
    status, body, _ = request(f"{base_url}/")
    if status != 200:
        raise SystemExit(f"index returned {status}")
    html = body.decode("utf-8", errors="replace")
    if '<div id="root">' not in html:
        raise SystemExit("the bundled SPA was not served at /")
    references = sorted(set(re.findall(r'(?:src|href)="(/assets/[^"]+)"', html)))
    if not references:
        raise SystemExit("index.html does not reference any /assets/ file")

    seen_js = seen_css = False
    for reference in references:
        status, asset, content_type = request(f"{base_url}{reference}")
        if status != 200:
            raise SystemExit(f"asset {reference} returned {status}")
        if not asset:
            raise SystemExit(f"asset {reference} is empty")
        if not content_type or content_type.startswith("text/html"):
            raise SystemExit(f"asset {reference} has unexpected content-type {content_type!r}")
        packaged = webdist / reference.lstrip("/")
        if not packaged.is_file():
            raise SystemExit(f"asset {reference} is not in the packaged webdist")
        if hashlib.sha256(asset).hexdigest() != hashlib.sha256(packaged.read_bytes()).hexdigest():
            raise SystemExit(f"served asset {reference} does not match the packaged file")
        if reference.endswith(".js"):
            seen_js = True
            if b"createRoot" not in asset and b"function" not in asset:
                raise SystemExit(f"asset {reference} does not look like JavaScript")
        if reference.endswith(".css"):
            seen_css = True
            if b"{" not in asset:
                raise SystemExit(f"asset {reference} does not look like CSS")
    if not (seen_js and seen_css):
        raise SystemExit("the served SPA did not load both JavaScript and CSS")


def verify_extras(wheel: Path, *, base: Path, env: dict[str, str], work: Path) -> None:
    for extra, modules in EXTRAS.items():
        venv = base / f"venv-{extra}"
        print(f"--- extra {extra} ---", flush=True)
        run(["uv", "venv", str(venv)], cwd=work, env=env)
        python = venv / "bin" / "python"
        run(
            ["uv", "pip", "install", "--python", str(python), f"{wheel}[{extra}]"],
            cwd=work,
            env=env,
        )
        # Import each module explicitly; a missing optional dependency must fail
        # only the extra that declares it.
        import_code = (
            "import importlib.metadata as m\n"
            + "import "
            + ", ".join(modules)
            + "\n"
            + "print({name: m.version(name) for name in "
            + repr(list(modules))
            + "})"
        )
        completed = run([str(python), "-c", import_code], cwd=work, env=env)
        print(completed.stdout.strip())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("wheel", type=Path)
    parser.add_argument(
        "--python",
        action="append",
        dest="pythons",
        help="Python version for the main venv (repeatable, e.g. 3.11 and 3.12)",
    )
    parser.add_argument("--skip-extras", action="store_true")
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args(argv)
    wheel = args.wheel.resolve()
    if not wheel.is_file():
        raise SystemExit(f"wheel not found: {wheel}")
    pythons = args.pythons or ["3.12"]

    for version in pythons:
        base = Path(tempfile.mkdtemp(prefix=f"voxmancer-wheelcheck-{version}-"))
        work = base / "work"
        work.mkdir()
        venv = base / "venv"
        data = base / "data"
        env = clean_env(base)
        python = venv / "bin" / "python"
        cli = venv / "bin" / "voxmancer"
        process: subprocess.Popen[bytes] | None = None
        print(f"=== Python {version} ===", flush=True)
        try:
            run(["uv", "venv", "--python", version, str(venv)], cwd=work, env=env)
            run(
                ["uv", "pip", "install", "--python", str(python), str(wheel)],
                cwd=work,
                env=env,
            )
            version_output = run([str(cli), "--version"], cwd=work, env=env).stdout.strip()
            if "0.1.0a0" not in version_output:
                raise SystemExit(f"unexpected version: {version_output!r}")
            print(version_output)

            provenance = package_provenance(python, work=work, env=env)
            venv_text = str(venv.resolve())
            for key in ("package", "alembic", "webdist"):
                if not provenance[key].startswith(venv_text):
                    raise SystemExit(f"{key} resolved outside the venv: {provenance[key]}")
                if str(ROOT) in provenance[key]:
                    raise SystemExit(f"{key} still points at the checkout: {provenance[key]}")
            config_path = alembic_provenance(python, work=work, env=env)
            if not config_path.startswith(venv_text):
                raise SystemExit(f"Alembic config resolved outside the venv: {config_path}")
            print(f"provenance: {provenance['package']}")

            server_base = server_env(
                env,
                VOXMANCER_DATA_DIR=str(data),
                VOXMANCER_ENGINE="fake",
                VOXMANCER_ALLOW_FAKE_ENGINE="true",
                VOXMANCER_TEST_MODE="false",
                VOXMANCER_HOST="127.0.0.1",
                VOXMANCER_AUTH_REQUIRED="false",
            )
            # R02: an unmigrated database must be refused, not auto-created.
            expect_startup_failure(
                cli, work=work, env=server_base, port=free_port(), marker="not migrated"
            )
            run([str(cli), "db", "upgrade"], cwd=work, env=server_base)
            current = run([str(cli), "db", "current"], cwd=work, env=server_base)
            head = re.search(r"([0-9a-f]{12}) \(head\)", current.stdout + current.stderr)
            if head is None:
                raise SystemExit(f"migration did not reach head: {current.stdout!r}")
            print(f"migrated: {head.group(1)}")
            # R02: a revision this build does not know must be refused too.
            run(
                [
                    str(python),
                    "-c",
                    "import sqlite3,sys;c=sqlite3.connect(sys.argv[1]);"
                    "c.execute(\"update alembic_version set version_num='badc0de'\");c.commit()",
                    str(data / "voxmancer.db"),
                ],
                cwd=work,
                env=server_base,
            )
            expect_startup_failure(
                cli,
                work=work,
                env=server_base,
                port=free_port(),
                marker="not supported by this build",
            )
            shutil.rmtree(data, ignore_errors=True)
            run([str(cli), "db", "upgrade"], cwd=work, env=server_base)
            key = (
                run(
                    [
                        str(cli),
                        "keys",
                        "create",
                        "--name",
                        "wheel-verify",
                        "--scopes",
                        "read,write,admin",
                    ],
                    cwd=work,
                    env=server_base,
                )
                .stdout.splitlines()[0]
                .strip()
            )

            # R02: production-shaped startup (auth required, no test mode).
            port = free_port()
            prod_env = server_env(
                server_base,
                VOXMANCER_AUTH_REQUIRED="true",
            )
            process = start_server(cli, work=work, env=prod_env, port=port, log=base / "server.log")
            base_url = f"http://127.0.0.1:{port}"
            if request(f"{base_url}/health")[0] != 200:
                raise SystemExit("/health is not 200")
            if request(f"{base_url}/ready")[0] != 200:
                raise SystemExit("/ready is not 200")
            if request(f"{base_url}/api/v1/engines")[0] != 401:
                raise SystemExit("auth is not enforced on the API")
            if request(f"{base_url}/api/v1/engines", token=key)[0] != 200:
                raise SystemExit("a valid API key was rejected")
            verify_assets(base_url, Path(provenance["webdist"]))
            print("server: liveness, readiness, auth and bundled assets OK")

            if not args.skip_extras:
                verify_extras(wheel, base=base, env=env, work=work)

            if args.keep:
                print(f"kept: {base}")
            else:
                shutil.rmtree(base, ignore_errors=True)
        except subprocess.CalledProcessError as exc:
            sys.stderr.write(exc.stdout or "")
            sys.stderr.write(exc.stderr or "")
            if args.keep:
                print(f"kept: {base}")
            return 1
        finally:
            if process is not None:
                stop(process)
            if not args.keep:
                shutil.rmtree(base, ignore_errors=True)

    print("wheel verification OK: provenance, schema refusal, production startup, assets")
    if not args.skip_extras:
        print("extras installed and imported in isolated venvs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
