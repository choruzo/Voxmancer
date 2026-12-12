from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import stat
import tarfile
from pathlib import Path

import pytest
from alembic import command

from voxmancer.backup import (
    BackupError,
    create_backup,
    restore_backup,
    verify_backup,
)
from voxmancer.db import alembic_config, create_engine, create_sessionmaker
from voxmancer.instance_lock import InstanceLock
from voxmancer.models_db import Artifact, AudioAsset, Job
from voxmancer.settings import Settings


def _settings(tmp_path: Path, monkeypatch) -> Settings:
    monkeypatch.setenv("VOXMANCER_DATA_DIR", str(tmp_path / "data"))
    settings = Settings(data_dir=tmp_path / "data", engine="fake", allow_fake_engine=True)
    settings.ensure_dirs()
    return settings


def _seed(settings: Settings) -> tuple[Path, Path]:
    command.upgrade(alembic_config(settings), "head")
    audio = settings.audio_dir / "source.bin"
    audio.write_bytes(b"audio-bytes")
    artifact = settings.artifact_dir / "analysis.json"
    artifact.write_text('{"ok": true}', encoding="utf-8")
    work = settings.work_dir / "normalized.wav"
    work.write_bytes(b"RIFF")

    async def run() -> None:
        engine = create_engine(settings)
        try:
            sessionmaker = create_sessionmaker(engine)
            async with sessionmaker() as session:
                session.add(
                    AudioAsset(
                        id="a" * 32,
                        sha256=hashlib.sha256(audio.read_bytes()).hexdigest(),
                        path=str(audio),
                        size_bytes=audio.stat().st_size,
                        duration_s=1.0,
                        sample_rate=16000,
                        channels=1,
                    )
                )
                session.add(
                    Job(
                        id="j" * 32,
                        audio_id="a" * 32,
                        status="completed",
                        engine_id="fake",
                        model_id="fake-model",
                        language="es",
                    )
                )
                await session.flush()
                session.add(
                    Artifact(
                        job_id="j" * 32,
                        kind="normalized_wav",
                        path=str(work),
                        size_bytes=work.stat().st_size,
                        sha256=hashlib.sha256(work.read_bytes()).hexdigest(),
                    )
                )
                session.add(
                    Artifact(
                        job_id="j" * 32,
                        kind="llm_summary",
                        path=str(artifact),
                        size_bytes=artifact.stat().st_size,
                        sha256=hashlib.sha256(artifact.read_bytes()).hexdigest(),
                    )
                )
                await session.commit()
        finally:
            await engine.dispose()

    asyncio.run(run())
    return audio, artifact


def _manifest(archive: Path) -> dict:
    with tarfile.open(archive, "r:gz") as handle:
        member = handle.getmember("manifest.json")
        extracted = handle.extractfile(member)
        assert extracted is not None
        return json.loads(extracted.read())


def test_backup_verify_and_restore_rewrites_paths(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path, monkeypatch)
    _seed(settings)
    archive = tmp_path / "backup.tar.gz"

    report = create_backup(settings.data_dir, archive)
    assert report["files"] >= 4
    assert stat.S_IMODE(archive.stat().st_mode) == 0o600
    manifest = _manifest(archive)
    assert manifest["schema_revision"]
    assert manifest["sensitive"] is True

    verified = verify_backup(archive)
    assert verified["files"] == report["files"]

    target = tmp_path / "restored"
    restored = restore_backup(archive, target)
    assert restored["rewritten_paths"] >= 1
    with sqlite3.connect(target / "voxmancer.db") as connection:
        audio_path = connection.execute("SELECT path FROM audio_assets").fetchone()[0]
        artifact_paths = {
            row[0] for row in connection.execute("SELECT path FROM artifacts").fetchall()
        }
        jobs = connection.execute("SELECT count(*) FROM jobs").fetchone()[0]
    assert audio_path.startswith(str(target))
    assert Path(audio_path).is_file()
    assert jobs == 1
    assert all(Path(path).is_file() for path in artifact_paths)
    assert all(path.startswith(str(target)) for path in artifact_paths)


def test_backup_refuses_while_the_scheduler_holds_the_lock(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path, monkeypatch)
    _seed(settings)
    lock = InstanceLock(settings.data_dir / ".scheduler.lock")
    lock.acquire()
    try:
        with pytest.raises(BackupError, match="scheduler is running"):
            create_backup(settings.data_dir, tmp_path / "backup.tar.gz")
    finally:
        lock.release()


def test_restore_refuses_a_non_empty_target(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path, monkeypatch)
    _seed(settings)
    archive = tmp_path / "backup.tar.gz"
    create_backup(settings.data_dir, archive)
    target = tmp_path / "restored"
    target.mkdir()
    (target / "keep.txt").write_text("do not overwrite", encoding="utf-8")
    with pytest.raises(BackupError, match="not empty"):
        restore_backup(archive, target)
    assert (target / "keep.txt").read_text(encoding="utf-8") == "do not overwrite"


def test_verify_rejects_a_hash_mismatch(tmp_path: Path) -> None:
    from voxmancer.backup import _write_archive

    staging = tmp_path / "staging"
    staging.mkdir()
    (staging / "voxmancer.db").write_bytes(b"not really a database")
    (staging / "manifest.json").write_text(
        json.dumps(
            {
                "schema": 1,
                "files": [
                    {
                        "path": "voxmancer.db",
                        "size_bytes": len(b"not really a database"),
                        "sha256": "0" * 64,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    archive = tmp_path / "bad.tar.gz"
    _write_archive(staging, archive)
    with pytest.raises(BackupError, match="hash mismatch"):
        verify_backup(archive)


def test_verify_rejects_an_unlisted_file(tmp_path: Path) -> None:
    from voxmancer.backup import _write_archive

    staging = tmp_path / "staging"
    staging.mkdir()
    data = b"payload"
    (staging / "voxmancer.db").write_bytes(data)
    (staging / "extra.bin").write_bytes(b"extra")
    (staging / "manifest.json").write_text(
        json.dumps(
            {
                "schema": 1,
                "files": [
                    {
                        "path": "voxmancer.db",
                        "size_bytes": len(data),
                        "sha256": hashlib.sha256(data).hexdigest(),
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    archive = tmp_path / "extra.tar.gz"
    _write_archive(staging, archive)
    with pytest.raises(BackupError, match="not listed"):
        verify_backup(archive)
