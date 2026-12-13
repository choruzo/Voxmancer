"""Build a release wheel and sdist with the frontend and migrations bundled.

Usage:
    python tools/build_release.py [--skip-frontend]

The build is deliberately explicit: the frontend is built first, then
``uv build`` produces both artifacts from the same tree. The script verifies
that the wheel contains the SPA, the Alembic config and the migration scripts,
and prints the SHA-256 of each artifact. It never publishes anything.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIRED_WHEEL = (
    "voxmancer/webdist/index.html",
    "voxmancer/alembic.ini",
    "voxmancer/migrations/env.py",
)
REQUIRED_SDIST = ("web/dist/index.html",)
_TEXT_SUFFIXES = (".py", ".txt", ".md", ".json", ".html", ".js", ".css", ".ini", ".toml")
# Built at runtime so this guard does not match its own source in the sdist.
_HOME_PREFIX = b"/" + b"home" + b"/"


def run(command: list[str], *, cwd: Path = ROOT, env: dict[str, str] | None = None) -> None:
    printable = " ".join(command)
    print(f"$ {printable}", flush=True)
    subprocess.run(command, cwd=cwd, check=True, env=env)


def source_date_epoch() -> str:
    """Pin the build timestamp so equivalent trees produce the same bytes.

    An explicit ``SOURCE_DATE_EPOCH`` wins (clean-tree repro builds set it);
    otherwise the current commit timestamp is used.
    """
    configured = os.environ.get("SOURCE_DATE_EPOCH")
    if configured:
        if not configured.isdigit():
            raise SystemExit("SOURCE_DATE_EPOCH must be a Unix timestamp")
        return configured
    try:
        value = subprocess.check_output(
            ["git", "log", "-1", "--format=%ct"], cwd=ROOT, text=True
        ).strip()
        return value or "0"
    except (OSError, subprocess.CalledProcessError):
        return "0"


def tool_versions() -> dict[str, str]:
    """Record the tools that produced the artifacts (M7-R05)."""
    versions: dict[str, str] = {}
    for name, command in (
        ("uv", ["uv", "--version"]),
        ("node", ["node", "--version"]),
        ("npm", ["npm", "--version"]),
        ("python", ["python3", "--version"]),
        ("ffmpeg", ["ffmpeg", "-version"]),
    ):
        try:
            output = subprocess.check_output(command, cwd=ROOT, text=True, stderr=subprocess.STDOUT)
        except (OSError, subprocess.CalledProcessError):
            versions[name] = "unavailable"
            continue
        versions[name] = output.splitlines()[0].strip()
    return versions


def build_frontend() -> None:
    run(["npm", "ci"], cwd=ROOT / "web")
    run(["npm", "run", "build"], cwd=ROOT / "web")
    index = ROOT / "web" / "dist" / "index.html"
    if not index.is_file():
        raise SystemExit("frontend build did not produce web/dist/index.html")


def check_wheel(path: Path) -> None:
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        for required in REQUIRED_WHEEL:
            if required not in names:
                raise SystemExit(f"wheel is missing {required}")
        assets = [name for name in names if name.startswith("voxmancer/webdist/assets/")]
        if not any(name.endswith(".js") for name in assets):
            raise SystemExit("wheel is missing the bundled JavaScript asset")
        if not any(name.endswith(".css") for name in assets):
            raise SystemExit("wheel is missing the bundled CSS asset")
        leaked = [
            name
            for name in names
            if "/__pycache__/" in name or name.endswith(".pyc") or name.startswith("tests/")
        ]
        if leaked:
            raise SystemExit(f"wheel contains development files: {leaked[:5]}")
        for name in names:
            if not name.endswith(_TEXT_SUFFIXES):
                continue
            data = archive.read(name)
            if str(ROOT).encode() in data or _HOME_PREFIX in data:
                raise SystemExit(f"wheel member leaks an absolute path: {name}")


def check_sdist(path: Path) -> None:
    with tarfile.open(path) as archive:
        relatives = [member.name.split("/", 1)[-1] for member in archive.getmembers()]
        names = set(relatives)
        for required in REQUIRED_SDIST:
            if required not in names:
                raise SystemExit(f"sdist is missing {required}")
        forbidden = (
            ".opencode/",
            "AGENTS.md",
            "benchmarks/",
            "node_modules/",
            "__pycache__",
            ".pytest_cache/",
            ".venv/",
        )
        leaked = [name for name in relatives if any(item in name for item in forbidden)]
        if leaked:
            raise SystemExit(f"sdist contains repository-only files: {leaked[:5]}")
        for member in archive.getmembers():
            if not member.isfile() or not member.name.endswith(_TEXT_SUFFIXES):
                continue
            handle = archive.extractfile(member)
            if handle is None:
                continue
            data = handle.read()
            if str(ROOT).encode() in data or _HOME_PREFIX in data:
                raise SystemExit(f"sdist member leaks an absolute path: {member.name}")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--skip-frontend",
        action="store_true",
        help="reuse web/dist instead of running npm (it must already exist)",
    )
    args = parser.parse_args(argv)
    if not args.skip_frontend:
        build_frontend()
    elif not (ROOT / "web" / "dist" / "index.html").is_file():
        raise SystemExit("web/dist/index.html is missing; run without --skip-frontend")

    run(["uv", "build"], env=dict(os.environ, SOURCE_DATE_EPOCH=source_date_epoch()))
    wheels = sorted((ROOT / "dist").glob("voxmancer-*.whl"))
    sdists = sorted((ROOT / "dist").glob("voxmancer-*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        raise SystemExit("expected exactly one wheel and one sdist in dist/")
    check_wheel(wheels[0])
    check_sdist(sdists[0])
    for artifact in (wheels[0], sdists[0]):
        print(f"sha256 {sha256(artifact)}  {artifact.name}")
    for name, version in tool_versions().items():
        print(f"tool {name}: {version}")
    print("release build OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
