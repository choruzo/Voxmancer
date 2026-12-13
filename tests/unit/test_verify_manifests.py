from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "tools" / "verify_manifests.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("verify_manifests", TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _manifest(**overrides):
    payload = {
        "schema_version": 1,
        "component": "model",
        "id": "fixture-model",
        "kind": "asr",
        "runtime": "test",
        "architecture": "fixture",
        "revision": "1",
        "source_url": "https://example.invalid/model",
        "license": {
            "code": "Apache-2.0",
            "weights": "Apache-2.0",
            "derivative": "Apache-2.0",
        },
        "file": "weights.bin",
        "size_bytes": 4,
        "sha256": None,
        "verified": None,
        "notes": "fixture",
    }
    payload.update(overrides)
    return payload


def test_repository_manifests_pass_schema_validation() -> None:
    tool = _load_tool()
    report = tool.verify(tool.MANIFEST_DIR, root=None, strict=False, only=None)
    assert report["manifests"]
    assert not report.get("strict_failure")
    identifiers = {entry["id"] for entry in report["manifests"]}
    assert "crispasr" in identifiers
    assert "cohere-transcribe-2.0-nano-q4_k" in identifiers


def test_manifest_must_distinguish_licences(tmp_path: Path) -> None:
    tool = _load_tool()
    manifest = _manifest()
    manifest["license"] = {"code": "MIT", "weights": "", "derivative": "MIT"}
    (tmp_path / "bad.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(tool.ManifestError, match="license must distinguish"):
        tool.verify(tmp_path, root=None, strict=False, only=None)


def test_manifest_rejects_a_malformed_hash(tmp_path: Path) -> None:
    tool = _load_tool()
    (tmp_path / "bad.json").write_text(json.dumps(_manifest(sha256="abc")), encoding="utf-8")
    with pytest.raises(tool.ManifestError, match="sha256"):
        tool.verify(tmp_path, root=None, strict=False, only=None)


def test_local_file_is_verified_against_the_expected_hash(tmp_path: Path) -> None:
    tool = _load_tool()
    data = b"RIFF"
    (tmp_path / "files").mkdir()
    (tmp_path / "files" / "weights.bin").write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    (tmp_path / "ok.json").write_text(json.dumps(_manifest(sha256=digest)), encoding="utf-8")
    report = tool.verify(tmp_path, root=tmp_path / "files", strict=True, only=None)
    assert report["verified"] == 1
    assert not report.get("strict_failure")


def test_strict_mode_fails_without_an_expected_hash(tmp_path: Path) -> None:
    tool = _load_tool()
    (tmp_path / "files").mkdir()
    (tmp_path / "files" / "weights.bin").write_bytes(b"RIFF")
    (tmp_path / "model.json").write_text(json.dumps(_manifest()), encoding="utf-8")
    report = tool.verify(tmp_path, root=tmp_path / "files", strict=True, only=None)
    assert report["unverified"] == 1
    assert report["strict_failure"] is True


def test_size_and_hash_mismatches_are_reported(tmp_path: Path) -> None:
    tool = _load_tool()
    (tmp_path / "files").mkdir()
    (tmp_path / "files" / "weights.bin").write_bytes(b"RIFF")
    correct = hashlib.sha256(b"RIFF").hexdigest()
    (tmp_path / "size.json").write_text(
        json.dumps(_manifest(size_bytes=999, sha256=correct)), encoding="utf-8"
    )
    report = tool.verify(tmp_path, root=tmp_path / "files", strict=False, only="fixture-model")
    assert report["mismatched"] == 1
    assert report["manifests"][0]["status"] == "size_mismatch"

    (tmp_path / "size.json").unlink()
    (tmp_path / "hash.json").write_text(json.dumps(_manifest(sha256="0" * 64)), encoding="utf-8")
    report = tool.verify(tmp_path, root=tmp_path / "files", strict=False, only=None)
    assert report["manifests"][0]["status"] == "hash_mismatch"


def test_missing_file_is_reported(tmp_path: Path) -> None:
    tool = _load_tool()
    (tmp_path / "files").mkdir()
    (tmp_path / "model.json").write_text(json.dumps(_manifest(sha256="0" * 64)), encoding="utf-8")
    report = tool.verify(tmp_path, root=tmp_path / "files", strict=True, only=None)
    assert report["missing"] == 1
    assert report["strict_failure"] is True
