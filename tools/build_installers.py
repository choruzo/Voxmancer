"""Bundle the committed Docker build inputs with the local setup assistant.

No model, engine, runtime, local configuration or application data is shipped.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import io
import subprocess
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_FILES = (
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
    "README.md",
    "pyproject.toml",
    "alembic.ini",
    "compose.yaml",
    ".dockerignore",
    "deploy/docker/Dockerfile",
    "deploy/docker/entrypoint.sh",
    "deploy/requirements",
    "deploy/models/manifests/crispasr-0.8.57.json",
    "deploy/models/manifests/cohere-transcribe-2.0-nano-q4_k.json",
    "deploy/models/manifests/cohere-transcribe-2.0-nano-q8_0.json",
    "src/voxmancer",
    "migrations",
    "web/public",
    "web/src",
    "web/index.html",
    "web/package.json",
    "web/package-lock.json",
    "web/tsconfig.json",
    "web/vite.config.ts",
)
ASSISTANT_FILES = (
    "installer/__init__.py",
    "installer/__main__.py",
    "installer/engine.py",
    "installer/server.py",
    "installer/ui/index.html",
    "installer/ui/installer.css",
    "installer/ui/installer.js",
    "docs/installers.md",
)


def inputs() -> dict[str, bytes]:
    raw = subprocess.check_output(["git", "archive", "HEAD", "--", *APP_FILES], cwd=ROOT)
    files = {}
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        for member in archive:
            if member.isfile():
                stream = archive.extractfile(member)
                assert stream is not None
                files[member.name] = stream.read()
    for name in ASSISTANT_FILES:
        files[name] = (ROOT / name).read_bytes()
    return files


def standalone(archive: Path, script: Path) -> None:
    """Ship one pipeable file that needs neither GitHub nor a second download."""
    data = archive.read_bytes()
    payload = base64.encodebytes(data).decode("ascii")
    digest = hashlib.sha256(data).hexdigest()
    script.write_text(
        f"""#!/bin/sh
set -eu
voxmancer_unpack() {{
    work=$(mktemp -d)
    trap 'rm -rf -- "$work"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM HUP
    base64 -d > "$work/package.tar.gz" <<'VOXMANCER_PAYLOAD'
{payload}VOXMANCER_PAYLOAD
    echo "{digest}  $work/package.tar.gz" | sha256sum -c --status - || {{
        echo "La verificación SHA-256 del instalador ha fallado." >&2
        exit 1
    }}
    tar -xzf "$work/package.tar.gz" -C "$work"
    sh "$work/Voxmancer/install.sh" "$@"
}}
voxmancer_unpack "$@" </dev/null
""",
        encoding="utf-8",
        newline="\n",
    )
    script.chmod(0o755)


def build(output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    files = inputs()
    windows = output / "Voxmancer-Windows-x64.zip"
    linux = output / "Voxmancer-Linux-x64.tar.gz"
    with zipfile.ZipFile(windows, "w") as archive:
        launcher = (ROOT / "install.cmd").read_text("utf-8").replace("\n", "\r\n").encode()
        for name, data in sorted({**files, "install.cmd": launcher}.items()):
            info = zipfile.ZipInfo("Voxmancer/" + name)
            archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
    with gzip.GzipFile(str(linux), mode="wb", mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w") as tar:
            for name, data in sorted(
                {**files, "install.sh": (ROOT / "install.sh").read_bytes()}.items()
            ):
                member = tarfile.TarInfo("Voxmancer/" + name)
                member.mode = 0o755 if name.endswith(".sh") else 0o644
                member.size = len(data)
                tar.addfile(member, io.BytesIO(data))
    script = output / "install.sh"
    standalone(linux, script)
    with (output / "SHA256SUMS").open("w", encoding="ascii", newline="\n") as checksums:
        for path in (linux, windows, script):
            checksums.write(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n")


if __name__ == "__main__":
    build(ROOT / "dist/installers")
