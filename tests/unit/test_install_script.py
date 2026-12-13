"""NFR-01 / NFR-15. Linux bootstrap over stdin, without network or Docker."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tools.build_installers import ROOT, build


@pytest.fixture
def remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> bytes:
    # CI has a shallow checkout. Stand in for codeload with a tiny source tree
    # and its own expected digest, leaving the URL and pin validation intact.
    script = (ROOT / "install.sh").read_bytes()
    revision = re.search(rb"revision=([0-9a-f]{40})\n", script)
    assert revision
    source = tmp_path / "source"
    (source / "installer").mkdir(parents=True)
    entry = source / "installer/__main__.py"
    entry.write_text("import sys; print(sys.argv[1:])")
    digest = hashlib.sha256(entry.read_bytes()).hexdigest()
    manifest = f"{digest}  ./installer/__main__.py\n".encode()
    expected = hashlib.sha256(manifest).hexdigest().encode()
    archive = shutil.make_archive(str(tmp_path / "bundle"), "gztar", tmp_path, "source")
    mock = tmp_path / "curl"
    mock.write_text(
        f"""#!/bin/sh
set -eu
while [ "$1" != -o ]; do shift; done
test "$3" = "https://codeload.github.com/choruzo/Voxmancer/tar.gz/{revision[1].decode()}"
cp "$ARCHIVE" "$2"
"""
    )
    mock.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("ARCHIVE", archive)
    return re.sub(rb"digest=[a-f0-9]{64}", b"digest=" + expected, script)


def piped(script: bytes, tmp_path: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    caller = tmp_path / "untrusted directory"
    caller.mkdir(exist_ok=True)
    (caller / "installer").mkdir(exist_ok=True)
    (caller / "installer/__main__.py").write_text("raise SystemExit(51)")
    temporary = tmp_path / "temporary files"
    temporary.mkdir(exist_ok=True)
    result = subprocess.run(
        ["sh", "-s", "--", *args],
        input=script,
        capture_output=True,
        cwd=caller,
        env=dict(os.environ, TMPDIR=str(temporary)),
        timeout=20,
    )
    assert list(temporary.iterdir()) == []
    return result


def test_pipe_uses_verified_checkout_not_callers_directory(tmp_path: Path, remote: bytes) -> None:
    result = piped(remote, tmp_path, "--cli", "--port", "8181")
    assert result.returncode == 0, result.stderr
    assert b"['--cli', '--port', '8181']" in result.stdout


def test_pipe_rejects_modified_source(tmp_path: Path, remote: bytes) -> None:
    (tmp_path / "source/installer/__main__.py").write_text("print('executed')")
    shutil.make_archive(str(tmp_path / "bundle"), "gztar", tmp_path, "source")
    result = piped(remote, tmp_path, "--help")
    assert result.returncode != 0 and b"SHA-256" in result.stderr
    assert b"executed" not in result.stdout


def test_pipe_stops_when_download_fails(tmp_path: Path, remote: bytes) -> None:
    (tmp_path / "bundle.tar.gz").unlink()
    result = piped(remote, tmp_path, "--help")
    assert result.returncode != 0
    assert not result.stdout


def test_single_file_package_can_run_offline(tmp_path: Path) -> None:
    build(tmp_path)
    script = (tmp_path / "install.sh").read_bytes()
    help_result = piped(script, tmp_path, "--help")
    assert help_result.returncode == 0 and b"--cli" in help_result.stdout
    invalid = piped(script, tmp_path, "--cli", "--port", "80")
    assert invalid.returncode != 0 and b"invalid_settings" in invalid.stderr
    assert piped(script[: len(script) // 2], tmp_path, "--help").returncode != 0


def test_single_file_package_rejects_tampered_body(tmp_path: Path) -> None:
    build(tmp_path)
    script = (tmp_path / "install.sh").read_bytes()
    # Corrupt the first base64 byte without breaking the shell syntax.
    corrupt = script.replace(b"VOXMANCER_PAYLOAD'\nH", b"VOXMANCER_PAYLOAD'\nA", 1)
    assert corrupt != script
    result = piped(corrupt, tmp_path, "--help")
    assert result.returncode != 0 and b"SHA-256" in result.stderr
