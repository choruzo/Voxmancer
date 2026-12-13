"""Verify model and engine provenance manifests without downloading anything.

The manifests under ``deploy/models/manifests/`` are the source of truth for
what a component is, where it came from, its licence and its expected SHA-256.
This tool only reads local files; it never downloads or redistributes weights.

Usage::

    python tools/verify_manifests.py                     # schema only
    python tools/verify_manifests.py --root /srv/models  # also verify files
    python tools/verify_manifests.py --root /srv/models --strict
    python tools/verify_manifests.py --root /srv/models --id cohere-transcribe-2.0-nano-q4_k

``--strict`` fails when a manifest has no expected SHA-256 or when a required
file is missing. Without ``--root`` the tool validates the metadata only: a hash
computed from a local file at startup is not provenance verification unless the
manifest records the expected value.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

MANIFEST_DIR = Path(__file__).resolve().parent.parent / "deploy" / "models" / "manifests"
REQUIRED = (
    "schema_version",
    "component",
    "id",
    "kind",
    "runtime",
    "architecture",
    "source_url",
    "license",
    "file",
    "size_bytes",
    "sha256",
)
LICENSE_KEYS = ("code", "weights", "derivative")
COMPONENTS = {"engine", "model"}
KINDS = {
    "asr-engine",
    "asr",
    "vad",
    "diarization-segmentation",
    "diarization-embedding",
}
_HASH = re.compile(r"^[0-9a-f]{64}$")


class ManifestError(ValueError):
    pass


def _validate(manifest: dict[str, Any], path: Path) -> None:
    missing = [key for key in REQUIRED if key not in manifest]
    if missing:
        raise ManifestError(f"{path.name}: missing fields: {', '.join(missing)}")
    if manifest["schema_version"] != 1:
        raise ManifestError(f"{path.name}: unsupported schema_version")
    if manifest["component"] not in COMPONENTS:
        raise ManifestError(f"{path.name}: unknown component {manifest['component']!r}")
    if manifest["kind"] not in KINDS:
        raise ManifestError(f"{path.name}: unknown kind {manifest['kind']!r}")
    if not isinstance(manifest["size_bytes"], int) or manifest["size_bytes"] <= 0:
        raise ManifestError(f"{path.name}: size_bytes must be a positive integer")
    digest = manifest["sha256"]
    if digest is not None and (not isinstance(digest, str) or not _HASH.match(digest)):
        raise ManifestError(f"{path.name}: sha256 must be 64 lowercase hex characters or null")
    license_block = manifest["license"]
    if not isinstance(license_block, dict):
        raise ManifestError(f"{path.name}: license must be an object")
    absent = [key for key in LICENSE_KEYS if not license_block.get(key)]
    if absent:
        raise ManifestError(
            f"{path.name}: license must distinguish code, weights and derivatives "
            f"(missing {', '.join(absent)})"
        )
    if not str(manifest["file"]).strip():
        raise ManifestError(f"{path.name}: file must not be empty")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _find(directory: Path, name: str) -> Path | None:
    matches = [path for path in directory.rglob(name) if path.is_file()]
    if len(matches) > 1:
        listed = ", ".join(str(path) for path in matches)
        raise ManifestError(f"more than one file named {name!r}: {listed}")
    return matches[0] if matches else None


def verify(
    manifest_dir: Path,
    *,
    root: Path | None,
    strict: bool,
    only: str | None,
) -> dict[str, Any]:
    manifests: list[tuple[Path, dict[str, Any]]] = []
    for path in sorted(manifest_dir.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise ManifestError(f"{path.name}: invalid JSON: {exc}") from exc
        if not isinstance(payload, dict):
            raise ManifestError(f"{path.name}: manifest must be an object")
        _validate(payload, path)
        if only is not None and payload["id"] != only:
            continue
        manifests.append((path, payload))
    if only is not None and not manifests:
        raise ManifestError(f"no manifest with id {only!r}")
    if not manifests:
        raise ManifestError(f"no manifests in {manifest_dir}")

    report: dict[str, Any] = {
        "manifests": [],
        "verified": 0,
        "unverified": 0,
        "missing": 0,
        "mismatched": 0,
    }
    for path, payload in manifests:
        entry: dict[str, Any] = {
            "id": payload["id"],
            "manifest": path.name,
            "sha256": payload["sha256"],
            "status": "schema_only",
        }
        if payload["sha256"] is None:
            report["unverified"] += 1
            entry["status"] = "no_expected_hash"
        elif root is not None:
            found = _find(root, str(payload["file"]))
            if found is None:
                report["missing"] += 1
                entry["status"] = "file_not_found"
            else:
                size = found.stat().st_size
                digest = _sha256(found)
                entry["path"] = str(found)
                entry["actual_size_bytes"] = size
                entry["actual_sha256"] = digest
                if size != payload["size_bytes"]:
                    report["mismatched"] += 1
                    entry["status"] = "size_mismatch"
                elif digest != payload["sha256"]:
                    report["mismatched"] += 1
                    entry["status"] = "hash_mismatch"
                else:
                    report["verified"] += 1
                    entry["status"] = "verified"
        else:
            entry["status"] = "metadata_ok"
        report["manifests"].append(entry)

    if strict and (report["unverified"] or report["missing"] or report["mismatched"]):
        report["strict_failure"] = True
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest-dir", type=Path, default=MANIFEST_DIR)
    parser.add_argument("--root", type=Path, help="directory containing local files to hash")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="fail on missing hashes, missing files or mismatches",
    )
    parser.add_argument("--id", dest="only", help="verify one manifest id")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)
    if args.strict and args.root is None:
        print("error: --strict requires --root to verify local files", file=sys.stderr)
        return 2
    if args.root is not None and not args.root.is_dir():
        print(f"error: --root is not a directory: {args.root}", file=sys.stderr)
        return 2
    try:
        report = verify(
            args.manifest_dir,
            root=args.root,
            strict=args.strict,
            only=args.only,
        )
    except ManifestError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        for entry in report["manifests"]:
            print(f"{entry['status']:<16} {entry['id']}")
        print(
            f"verified={report['verified']} unverified={report['unverified']} "
            f"missing={report['missing']} mismatched={report['mismatched']}"
        )
    return 1 if report.get("strict_failure") else 0


if __name__ == "__main__":
    raise SystemExit(main())
