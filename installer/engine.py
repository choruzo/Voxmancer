"""Prepare a fresh, isolated Voxmancer deployment using the local Docker CLI."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import platform
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1]
VERSION: str = tomllib.loads((SOURCE / "pyproject.toml").read_text("utf-8"))["project"]["version"]
MANIFESTS = SOURCE / "deploy/models/manifests"
ENGINE_ARCHIVE = "crispasr-linux-x86_64.tar.gz"
ENGINE_DIGEST = "fbe7f34ce647eb0c76e020bc2295c37d17ae8f166a3a9f009c16877aaec838d4"
ENGINE_SIZE = 45_770_855
STEPS = ("check", "engine", "model", "build", "database", "key", "start")
Progress = Callable[[str, int], None]


class InstallError(Exception):
    """Only these stable codes are safe to show in the browser."""


@dataclass(frozen=True)
class Options:
    port: int = 8080
    threads: int = 4
    model: str = "q4_k"

    def __post_init__(self) -> None:
        if (
            type(self.port) is not int
            or not 1024 <= self.port <= 65535
            or type(self.threads) is not int
            or not 1 <= self.threads <= 8
            or self.model not in ("q4_k", "q8_0")
        ):
            raise InstallError("invalid_settings")


def destination() -> Path:
    if os.name == "nt":
        return Path(os.environ["LOCALAPPDATA"]) / "Voxmancer" / "docker"
    return (
        Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "voxmancer/docker"
    )


def download(url: str, dest: Path, size: int, digest: str, progress: Callable[[int], None]) -> None:
    """Bound downloads and publish only verified files, including on retry."""
    checksum = hashlib.sha256()
    count = 0
    try:
        response = urllib.request.urlopen(url, timeout=60)
    except (OSError, http.client.HTTPException) as exc:
        raise InstallError("download_failed") from exc
    with response, dest.open("xb") as out:
        if not response.geturl().startswith("https://"):
            raise InstallError("download_failed")
        while True:
            try:
                chunk = response.read(512 * 1024)
            except (OSError, http.client.HTTPException) as exc:
                raise InstallError("download_failed") from exc
            if not chunk:
                break
            count += len(chunk)
            if count > size:
                raise InstallError("checksum_mismatch")
            checksum.update(chunk)
            out.write(chunk)
            progress(min(count * 100 // size, 99))
    if count != size or checksum.hexdigest() != digest:
        raise InstallError("checksum_mismatch")
    dest.chmod(0o644)
    progress(100)


def extract_engine(archive: Path, directory: Path, binary_hash: str) -> None:
    # Never use paths, special files, links or permissions supplied by a tar member.
    directory.mkdir()
    with tarfile.open(archive, "r:gz") as bundle:
        for entry in bundle:
            if not entry.isfile():
                continue
            match = re.fullmatch(r"crispasr-linux-x86_64/([A-Za-z0-9_.-]+)", entry.name)
            if not match or match[1] in (".", ".."):
                raise InstallError("checksum_mismatch")
            stream = bundle.extractfile(entry)
            if stream is None:
                raise InstallError("checksum_mismatch")
            target = directory / match[1]
            with stream, target.open("xb") as output:
                shutil.copyfileobj(stream, output)
            target.chmod(0o755 if match[1] == "crispasr" else 0o644)
    with (directory / "crispasr").open("rb") as binary:
        if hashlib.file_digest(binary, "sha256").hexdigest() != binary_hash:
            raise InstallError("checksum_mismatch")
    directory.chmod(0o755)


def docker(*args: str, cwd: Path, error: str, timeout: int = 30) -> str:
    # Do not import the operator's Compose project/profile or application secrets.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("COMPOSE_", "VOXMANCER_"))}
    env.pop("BUILDX_BUILDER", None)
    try:
        result = subprocess.run(
            ["docker", *args],
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL if args[0] == "build" else subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise InstallError(error) from exc
    return (result.stdout or b"").decode("utf-8", "replace").strip()


def supports_avx2() -> bool:
    if sys.platform == "win32":
        import ctypes

        # PF_AVX2_INSTRUCTIONS_AVAILABLE
        return bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(40))
    return "avx2" in Path("/proc/cpuinfo").read_text().split()


def preflight() -> None:
    if platform.system() not in ("Linux", "Windows") or platform.machine().lower() not in (
        "amd64",
        "x86_64",
    ):
        raise InstallError("unsupported_platform")
    if not supports_avx2():
        raise InstallError("unsupported_platform")
    endpoint = docker(
        "context",
        "inspect",
        "--format",
        "{{.Endpoints.docker.Host}}",
        cwd=SOURCE,
        error="docker_unavailable",
    )
    if not os.environ.get("DOCKER_CONTEXT"):
        endpoint = os.environ.get("DOCKER_HOST") or endpoint
    if not endpoint.startswith(("unix://", "npipe://")):
        raise InstallError("docker_unavailable")
    server = docker(
        "info", "--format", "{{.OSType}}/{{.Architecture}}", cwd=SOURCE, error="docker_unavailable"
    )
    if server not in ("linux/x86_64", "linux/amd64"):
        raise InstallError("unsupported_platform")
    version = docker("compose", "version", "--short", cwd=SOURCE, error="compose_unavailable")
    match = re.match(r"v?(\d+)\.(\d+)", version)
    if not match or (int(match[1]), int(match[2])) < (2, 24):
        raise InstallError("compose_unavailable")


def ready(port: int) -> bool:
    # Do not use a system proxy for requests to the local application.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{port}/ready", timeout=5) as response:
            status = json.loads(response.read(65536))
            return isinstance(status, dict) and status.get("ready") is True
    except (ValueError, OSError):
        return False


class Deployment:
    """A session can retry its own failed start, never adopt an existing installation."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.project = "voxmancer-" + secrets.token_hex(6)
        self._owned = False
        self._pending_key: str | None = None
        self._configured: Options | None = None

    def _configure(self, settings: Options, binary: str, filename: str, digest: str) -> None:
        # Relative paths resolve on either host, including Windows paths with spaces.
        (self.path / ".env").write_text(
            f"COMPOSE_PROJECT_NAME={self.project}\n"
            f"VOXMANCER_IMAGE=voxmancer-local:{self.project}\n"
            f"VOXMANCER_PUBLISHED_PORT={settings.port}\n"
            "VOXMANCER_CONTAINER_ENV_FILE=./container.env\n",
            encoding="utf-8",
        )
        (self.path / "container.env").write_text(
            "VOXMANCER_ENGINE=crispasr-cli\n"
            "VOXMANCER_CRISPASR_BIN=/opt/crispasr/crispasr\n"
            f"VOXMANCER_CRISPASR_SHA256={binary}\n"
            f"VOXMANCER_CRISPASR_MODEL=/models/{filename}\n"
            f"VOXMANCER_CRISPASR_MODEL_SHA256={digest}\n"
            f"VOXMANCER_CRISPASR_THREADS={settings.threads}\n"
            "VOXMANCER_CRISPASR_MAX_CONCURRENCY=1\n"
            "VOXMANCER_MAX_CONCURRENT_JOBS=1\n",
            encoding="utf-8",
        )
        shutil.copyfile(SOURCE / "compose.yaml", self.path / "compose.yaml")

    def _compose(self, *args: str, error: str) -> str:
        return docker(
            "compose",
            "-p",
            self.project,
            "-f",
            "compose.yaml",
            *args,
            cwd=self.path,
            error=error,
            timeout=180,
        )

    def _check_port(self, port: int) -> None:
        try:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", port))
        except OSError as exc:
            # A failed readiness probe can leave this session's service running.
            if self._pending_key is not None:
                published = self._compose("port", "voxmancer", "8080", error="port_busy")
                if published == f"127.0.0.1:{port}":
                    return
            raise InstallError("port_busy") from exc

    def install(self, settings: Options, report: Progress) -> str:
        report("check", 0)
        if self.path.exists() and not self._owned:
            raise InstallError("already_installed")
        preflight()
        self._check_port(settings.port)
        if self._pending_key is not None and settings == self._configured:
            return self._start(settings, report)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        engine = json.loads((MANIFESTS / "crispasr-0.8.57.json").read_text("utf-8"))
        model = json.loads(
            (MANIFESTS / f"cohere-transcribe-2.0-nano-{settings.model}.json").read_text("utf-8")
        )
        with tempfile.TemporaryDirectory(dir=self.path.parent) as tmp:
            stage = Path(tmp)
            report("engine", 0)
            download(
                engine["source_url"].replace("/tag/", "/download/") + "/" + ENGINE_ARCHIVE,
                stage / ENGINE_ARCHIVE,
                ENGINE_SIZE,
                ENGINE_DIGEST,
                lambda n: report("engine", n),
            )
            extract_engine(stage / ENGINE_ARCHIVE, stage / "crispasr", engine["sha256"])
            report("model", 0)
            download(
                model["source_url"],
                stage / model["file"],
                model["size_bytes"],
                model["sha256"],
                lambda n: report("model", n),
            )
            report("build", 0)
            docker(
                "build",
                "-f",
                "deploy/docker/Dockerfile",
                "-t",
                f"voxmancer-local:{self.project}",
                ".",
                cwd=SOURCE,
                error="build_failed",
                timeout=3600,
            )
            if not self._owned:
                try:
                    self.path.mkdir(mode=0o700)
                except FileExistsError as exc:
                    raise InstallError("already_installed") from exc
                self._owned = True
            if not (self.path / "crispasr").exists():
                (stage / "crispasr").rename(self.path / "crispasr")
            models = self.path / "models"
            models.mkdir(exist_ok=True)
            models.chmod(0o755)
            (stage / model["file"]).replace(models / model["file"])
        self._configured = None
        self._configure(settings, engine["sha256"], model["file"], model["sha256"])
        self._configured = settings
        report("database", 0)
        run = ("run", "--rm", "-T", "voxmancer")
        if not self._pending_key:
            self._compose(*run, "db", "upgrade", error="database_failed")
            report("key", 0)
            # The API intentionally refuses to start without a first key.
            key = self._compose(
                *run,
                "keys",
                "create",
                "--name",
                "admin",
                "--scopes",
                "read,write,admin",
                error="key_failed",
            )
            if not re.fullmatch(r"vox_[a-f0-9]{8}_[A-Za-z0-9_-]{43}", key):
                raise InstallError("key_failed")
            self._pending_key = key
        return self._start(settings, report)

    def _start(self, settings: Options, report: Progress) -> str:
        assert self._pending_key is not None
        report("start", 0)
        self._compose(
            "up",
            "-d",
            "--no-build",
            "--wait",
            "--wait-timeout",
            "120",
            "voxmancer",
            error="start_failed",
        )
        if not ready(settings.port):
            raise InstallError("start_failed")
        report("start", 100)
        self._owned = False
        key, self._pending_key = self._pending_key, None
        return key
