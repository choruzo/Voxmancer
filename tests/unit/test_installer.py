"""NFR-01 / NFR-06 / NFR-15: offline contracts for the Docker installers."""

from __future__ import annotations

import hashlib
import http.client
import io
import json
import socket
import tarfile
import threading
import time
import zipfile
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from installer import engine
from installer.engine import Deployment, InstallError, Options
from installer.server import Assistant
from tools.build_installers import build

SETTINGS = {"port": 8181, "threads": 2, "model": "q8_0"}


@pytest.fixture
def assistant(tmp_path: Path) -> Iterator[Assistant]:
    server = Assistant(Deployment(tmp_path / "docker"), Options())
    thread = threading.Thread(target=server.run)
    thread.start()
    try:
        yield server
    finally:
        server.closed.set()
        thread.join(timeout=3)
        assert not thread.is_alive()


def request(
    server: Assistant,
    path: str,
    body: bytes | None = None,
    **headers: str,
) -> tuple[int, bytes]:
    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
    try:
        auth = {"X-Installer-Token": server.token, "Content-Type": "application/json"}
        client.request("POST" if body is not None else "GET", path, body, auth | headers)
        response = client.getresponse()
        assert response.getheader("Cache-Control") == "no-store"
        assert not response.getheader("Access-Control-Allow-Origin")
        return response.status, response.read()
    finally:
        client.close()


def test_loopback_session_and_file_allowlist(assistant: Assistant) -> None:
    assert assistant.server_address[0] == "127.0.0.1"
    for path in ("/", "/installer.css", "/installer.js", "/theme.css"):
        status, content = request(assistant, path)
        assert status == 200 and assistant.token.encode() not in content
    assert request(assistant, "/../pyproject.toml")[0] == 404
    for headers in (
        {"X-Installer-Token": ""},
        {"Origin": "https://example.com"},
        {"Host": "example.com"},
    ):
        assert request(assistant, "/api/status", None, **headers)[0] == 403
        assert request(assistant, "/api/install", b"{}", **headers)[0] == 403
    assert request(assistant, "/api/install")[0] == 404
    assert request(assistant, "/api/install", b"x" * 2048)[0] == 400
    assert request(assistant, "/api/install", b"[]")[0] == 400
    assert request(assistant, "/api/install", b"{}", **{"Content-Type": "text/plain"})[0] == 400
    assert assistant.status["phase"] == "idle"


@pytest.mark.parametrize(
    "extra",
    [
        {"port": 80},
        {"port": 65536},
        {"threads": True},
        {"threads": 9},
        {"threads": 2.0},
        {"model": "../config"},
        {"model": []},
        {"path": "custom"},
        {"port": "8080"},
    ],
)
def test_invalid_input_never_starts_install(tmp_path: Path, extra: dict[str, object]) -> None:
    with Assistant(Deployment(tmp_path), Options()) as server:
        assert server.request_api("/api/install", {**SETTINGS, **extra})[0] == 400
        assert server.status["phase"] == "idle"


def test_serialized_install_retry_and_single_key(assistant: Assistant) -> None:
    started = threading.Event()
    release = threading.Event()
    key = "test-only-once"

    def run(options: Options, report: engine.Progress) -> str:
        assert options == Options(8181, 2, "q8_0")
        report("model", 47)
        started.set()
        assert release.wait(5)
        return key

    def wait_for(phase: str) -> None:
        for _ in range(100):
            if json.loads(request(assistant, "/api/status")[1])["phase"] == phase:
                return
            time.sleep(0.01)
        pytest.fail(f"missing phase {phase}")

    payload = json.dumps(SETTINGS).encode()
    with patch.object(assistant.deployment, "install", side_effect=InstallError("port_busy")):
        assert request(assistant, "/api/install", payload)[0] == 202
        wait_for("error")
        assert assistant.status["error"] == "port_busy"
    with patch.object(assistant.deployment, "install", side_effect=run):
        assert request(assistant, "/api/install", payload)[0] == 202
        assert started.wait(3)
        try:
            assert json.loads(request(assistant, "/api/status")[1])["progress"] == 47
            for path in ("/api/install", "/api/close", "/api/key"):
                assert request(assistant, path, b"{}")[0] == 409
        finally:
            release.set()
        wait_for("done")
    assert key.encode() not in request(assistant, "/api/status")[1]
    assert request(assistant, "/api/install", payload)[0] == 409
    assert request(assistant, "/api/key")[0] == 404
    assert json.loads(request(assistant, "/api/key", b"{}")[1]) == {"key": key}
    assert request(assistant, "/api/key", b"{}")[0] == 409
    assert request(assistant, "/api/close", b"{}")[0] == 200
    assert assistant.closed.is_set()


def test_expired_session_stops(tmp_path: Path) -> None:
    server = Assistant(Deployment(tmp_path), Options())
    server.deadline = 0
    server.run()
    assert server.closed.is_set()


@pytest.mark.parametrize(
    ("endpoint", "server", "version", "error"),
    [
        ("npipe:////./pipe/docker_engine", "linux/amd64", "2.24.0", ""),
        ("unix:///run/docker.sock", "linux/x86_64", "v5.6.1", ""),
        ("ssh://remote", "linux/amd64", "2.24.0", "docker_unavailable"),
        ("unix:///run/docker.sock", "windows/amd64", "2.24.0", "unsupported_platform"),
        ("unix:///run/docker.sock", "linux/aarch64", "2.24.0", "unsupported_platform"),
        ("unix:///run/docker.sock", "linux/amd64", "v2.23.9", "compose_unavailable"),
    ],
)
def test_local_linux_engine_only(
    monkeypatch: pytest.MonkeyPatch, endpoint: str, server: str, version: str, error: str
) -> None:
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.setattr(engine, "supports_avx2", lambda: True)
    monkeypatch.setattr(engine, "docker", Mock(side_effect=[endpoint, server, version]))
    if error:
        with pytest.raises(InstallError, match=error):
            engine.preflight()
    else:
        engine.preflight()


@pytest.mark.parametrize("data", [b"too long", b"bad", b"no"])
def test_verify_size_and_digest(tmp_path: Path, data: bytes) -> None:
    class Response(io.BytesIO):
        def geturl(self) -> str:
            return "https://example.com"

    digest = hashlib.sha256(b"yes").hexdigest()
    with patch("urllib.request.urlopen", return_value=Response(data)):
        with pytest.raises(InstallError, match="checksum_mismatch"):
            engine.download("https://example.com", tmp_path / "file", 3, digest, Mock())


def test_engine_rejects_traversal(tmp_path: Path) -> None:
    archive = tmp_path / "bundle.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.addfile(tarfile.TarInfo("crispasr-linux-x86_64/../escape"))
    with pytest.raises(InstallError, match="checksum_mismatch"):
        engine.extract_engine(archive, tmp_path / "crispasr", "")
    assert not (tmp_path / "escape").exists()


def test_deployment_isolation_and_retry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, ...]] = []
    secret = "vox_" + "0" * 8 + "_" + "a" * 43

    def docker(*args: str, cwd: Path, error: str, timeout: int) -> str:
        calls.append(args)
        return secret if "keys" in args else ""

    def fake_download(
        url: str, path: Path, size: int, digest: str, report: engine.Progress
    ) -> None:
        path.touch()

    monkeypatch.setattr(engine, "preflight", Mock())
    monkeypatch.setattr(engine, "docker", docker)
    monkeypatch.setattr(engine, "download", fake_download)
    monkeypatch.setattr(engine, "extract_engine", lambda file, directory, digest: directory.mkdir())
    monkeypatch.setattr(engine, "ready", Mock(side_effect=[False, True]))
    target = tmp_path / "with spaces" / "docker"
    deploy = Deployment(target)
    monkeypatch.setattr(deploy, "_check_port", Mock())
    with pytest.raises(InstallError, match="start_failed"):
        deploy.install(Options(), Mock())
    assert deploy.install(Options(8181, 2, "q8_0"), Mock()) == secret
    assert sum("keys" in call for call in calls) == 1
    assert "upgrade" in calls[1] and "keys" in calls[2] and "--wait" in calls[3]
    assert "VOXMANCER_PUBLISHED_PORT=8181" in (target / ".env").read_text()
    env = (target / "container.env").read_text()
    assert secret not in env and "q8_0.gguf" in env and "THREADS=2" in env
    assert "CRISPASR_SHA256=" in env and "CRISPASR_MODEL_SHA256=" in env
    for instance in (deploy, Deployment(target)):
        with pytest.raises(InstallError, match="already_installed"):
            instance.install(Options(), Mock())
    assert (target / "container.env").read_text() == env


def test_retry_after_start_checks_who_publishes_the_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    deploy = Deployment(tmp_path / "docker")
    key = "vox_" + "1" * 8 + "_" + "b" * 43
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        with pytest.raises(InstallError, match="port_busy"):
            deploy._check_port(port)
    options = Options(port=port)
    calls: list[tuple[str, ...]] = []
    published = ""

    def docker(*args: str, cwd: Path, error: str, timeout: int = 30) -> str:
        calls.append(args)
        if args[:2] == ("context", "inspect"):
            return "unix:///run/docker.sock"
        if args[0] == "info":
            return "linux/amd64"
        if args[:2] == ("compose", "version"):
            return "2.24.0"
        if args[-3:] == ("port", "voxmancer", "8080"):
            assert cwd == deploy.path and deploy.project in args
            return published
        return key if "keys" in args else ""

    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.setattr(engine, "supports_avx2", lambda: True)
    monkeypatch.setattr(engine, "docker", docker)
    monkeypatch.setattr(engine, "download", lambda url, path, *args: path.touch())
    monkeypatch.setattr(engine, "extract_engine", lambda file, directory, digest: directory.mkdir())
    monkeypatch.setattr(engine, "ready", Mock(side_effect=[False, True]))
    with pytest.raises(InstallError, match="start_failed"):
        deploy.install(options, Mock())
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", port))
        listener.listen()
        # A listener alone is insufficient, even with an outstanding key.
        with pytest.raises(InstallError, match="port_busy"):
            deploy.install(options, Mock())
        published = f"127.0.0.1:{port}"
        assert deploy.install(options, Mock()) == key
    assert sum("keys" in call for call in calls) == 1
    assert sum(call[0] == "build" for call in calls) == 1
    assert sum("up" in call for call in calls) == 2


def test_installers_reproducible_and_scoped(tmp_path: Path) -> None:
    build(tmp_path)
    checksums = (tmp_path / "SHA256SUMS").read_bytes()
    build(tmp_path)
    assert checksums == (tmp_path / "SHA256SUMS").read_bytes()
    with tarfile.open(tmp_path / "Voxmancer-Linux-x64.tar.gz") as tar:
        assert tar.getmember("Voxmancer/install.sh").mode & 0o111
        names = set(tar.getnames()) - {"Voxmancer/install.sh"}
    with zipfile.ZipFile(tmp_path / "Voxmancer-Windows-x64.zip") as archive:
        assert names == set(archive.namelist()) - {"Voxmancer/install.cmd"}
        assert b"\r\n" in archive.read("Voxmancer/install.cmd")
    assert {
        "Voxmancer/deploy/docker/Dockerfile",
        "Voxmancer/installer/ui/index.html",
        "Voxmancer/web/src/styles/app.css",
        "Voxmancer/installer/__main__.py",
    } <= names
    assert not any(name.endswith((".env", ".wav", ".gguf", ".db", ".pyc")) for name in names)
