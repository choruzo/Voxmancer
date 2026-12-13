"""Prove that equivalent clean trees produce byte-identical release artifacts.

Usage:
    python tools/repro_build.py [--source-date-epoch N]

Dockerfiles and operators need more than "it built once": the same source must
produce the same bytes. This script exports two clean trees with ``git
archive`` (so untracked files and local caches cannot leak in), copies the
already-built frontend into both, builds wheel + sdist with a pinned
``SOURCE_DATE_EPOCH`` and compares the SHA-256 values. It then rebuilds the
wheel from the sdist with ``uv build --offline`` and no Node, which is the
offline scenario a packager needs. Nothing is published.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIRED_WHEEL = (
    "voxmancer/webdist/index.html",
    "voxmancer/alembic.ini",
    "voxmancer/migrations/env.py",
)


def run(command: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> None:
    print(f"$ {command[0]} ... ({cwd})", flush=True)
    subprocess.run(command, cwd=cwd, check=True, env=env, stdout=subprocess.DEVNULL)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def source_date_epoch() -> str:
    configured = os.environ.get("SOURCE_DATE_EPOCH")
    if configured:
        return configured
    return subprocess.check_output(
        ["git", "log", "-1", "--format=%ct"], cwd=ROOT, text=True
    ).strip()


def export_tree(destination: Path) -> None:
    destination.mkdir(parents=True)
    archive = subprocess.Popen(
        ["git", "archive", "HEAD"], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    assert archive.stdout is not None
    extract = subprocess.run(
        ["tar", "-x", "-C", str(destination)],
        stdin=archive.stdout,
        capture_output=True,
        check=False,
    )
    _, errors = archive.communicate()
    if archive.returncode != 0 or extract.returncode != 0:
        raise SystemExit(f"git archive failed: {errors.decode(errors='replace')}")
    dist = ROOT / "web" / "dist"
    if not (dist / "index.html").is_file():
        raise SystemExit("web/dist is missing; run tools/build_release.py first")
    shutil.copytree(dist, destination / "web" / "dist", dirs_exist_ok=True)


def build(directory: Path, out: Path, epoch: str) -> tuple[Path, Path]:
    out.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, SOURCE_DATE_EPOCH=epoch)
    run(["uv", "build", "--out-dir", str(out)], cwd=directory, env=env)
    wheels = sorted(out.glob("voxmancer-*.whl"))
    sdists = sorted(out.glob("voxmancer-*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        raise SystemExit(f"expected one wheel and one sdist in {out}")
    return wheels[0], sdists[0]


def rebuild_wheel_from_sdist(sdist: Path, out: Path, epoch: str) -> Path:
    extract_dir = out / "sdist-tree"
    extract_dir.mkdir(parents=True)
    with tarfile.open(sdist) as archive:
        archive.extractall(extract_dir, filter="data")
    roots = [entry for entry in extract_dir.iterdir() if entry.is_dir()]
    if len(roots) != 1:
        raise SystemExit("unexpected sdist layout")
    env = dict(os.environ, SOURCE_DATE_EPOCH=epoch, UV_OFFLINE="1")
    run(["uv", "build", "--wheel", "--out-dir", str(out)], cwd=roots[0], env=env)
    wheels = sorted(out.glob("voxmancer-*.whl"))
    if len(wheels) != 1:
        raise SystemExit("sdist rebuild did not produce exactly one wheel")
    return wheels[0]


def check_wheel(path: Path) -> None:
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        missing = [name for name in REQUIRED_WHEEL if name not in names]
        if missing:
            raise SystemExit(f"wheel is missing {missing}")
        assets = [name for name in names if name.startswith("voxmancer/webdist/assets/")]
        if not any(name.endswith(".js") for name in assets):
            raise SystemExit("wheel is missing the bundled JavaScript asset")
        if not any(name.endswith(".css") for name in assets):
            raise SystemExit("wheel is missing the bundled CSS asset")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-date-epoch", default=None)
    args = parser.parse_args(argv)
    epoch = args.source_date_epoch or source_date_epoch()
    if not epoch.isdigit():
        raise SystemExit("SOURCE_DATE_EPOCH must be a Unix timestamp")

    base = Path(tempfile.mkdtemp(prefix="voxmancer-repro-"))
    try:
        tree_a = base / "tree-a"
        tree_b = base / "tree-b"
        export_tree(tree_a)
        export_tree(tree_b)
        wheel_a, sdist_a = build(tree_a, base / "out-a", epoch)
        wheel_b, sdist_b = build(tree_b, base / "out-b", epoch)
        check_wheel(wheel_a)

        results = {
            "wheel-a": sha256(wheel_a),
            "wheel-b": sha256(wheel_b),
            "sdist-a": sha256(sdist_a),
            "sdist-b": sha256(sdist_b),
        }
        if results["wheel-a"] != results["wheel-b"]:
            raise SystemExit(f"wheels differ: {results['wheel-a']} != {results['wheel-b']}")
        if results["sdist-a"] != results["sdist-b"]:
            raise SystemExit(f"sdists differ: {results['sdist-a']} != {results['sdist-b']}")

        rebuilt = rebuild_wheel_from_sdist(sdist_a, base / "sdist-rebuild", epoch)
        check_wheel(rebuilt)
        results["wheel-from-sdist"] = sha256(rebuilt)
        if results["wheel-from-sdist"] != results["wheel-a"]:
            raise SystemExit(
                "the wheel rebuilt from the sdist differs from the direct wheel: "
                f"{results['wheel-from-sdist']} != {results['wheel-a']}"
            )

        print(f"SOURCE_DATE_EPOCH {epoch}")
        for key, value in results.items():
            print(f"sha256 {value}  {key}")
        print("reproducible build OK (two clean trees + offline wheel from sdist)")
        return 0
    finally:
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
