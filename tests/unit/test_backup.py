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
    _confine_stored_path,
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


def test_backup_rejects_linked_preferences(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(tmp_path, monkeypatch)
    _seed(settings)
    outside = tmp_path / "outside"
    outside.mkdir()
    (settings.data_dir / "preferences").symlink_to(outside, target_is_directory=True)
    with pytest.raises(BackupError, match="symlink"):
        create_backup(settings.data_dir, tmp_path / "archive.tar.gz")


def test_backup_verify_and_restore_rewrites_paths(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path, monkeypatch)
    _seed(settings)
    preference = Path("preferences/resident.json")
    (settings.data_dir / preference).parent.mkdir()
    (settings.data_dir / preference).write_text('{"idle_timeout_s":60}')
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
    assert (target / preference).read_text() == (settings.data_dir / preference).read_text()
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


# --------------------------------------------------------------------------- #
# M7-R15: path confinement
# --------------------------------------------------------------------------- #


def test_confine_rejects_a_shared_prefix(tmp_path: Path) -> None:
    source = tmp_path / "data"
    target = tmp_path / "restored"
    with pytest.raises(BackupError, match="outside the data directory"):
        _confine_stored_path(str(tmp_path / "data-evil" / "audio" / "x.wav"), str(source), target)


def test_confine_rejects_parent_components(tmp_path: Path) -> None:
    target = tmp_path / "restored"
    with pytest.raises(BackupError, match="escapes"):
        _confine_stored_path("../../etc/passwd", str(tmp_path / "data"), target)
    with pytest.raises(BackupError, match="escapes"):
        _confine_stored_path(
            str(tmp_path / "data" / ".." / "etc" / "passwd"), str(tmp_path / "data"), target
        )


def test_confine_rejects_an_absolute_path_outside_every_base(tmp_path: Path) -> None:
    with pytest.raises(BackupError, match="outside the data directory"):
        _confine_stored_path("/etc/passwd", str(tmp_path / "data"), tmp_path / "restored")


def test_confine_maps_sources_and_relatives(tmp_path: Path) -> None:
    source = tmp_path / "data"
    target = tmp_path / "restored"
    assert _confine_stored_path(str(source / "audio" / "a.wav"), str(source), target) == (
        target / "audio" / "a.wav"
    )
    assert _confine_stored_path("audio/a.wav", str(source), target) == target / "audio" / "a.wav"
    assert _confine_stored_path(str(target / "audio" / "a.wav"), str(source), target) == (
        target / "audio" / "a.wav"
    )


def test_confine_rebases_working_directory_relative_paths(tmp_path: Path) -> None:
    source = tmp_path / "data"
    target = tmp_path / "restored"
    assert _confine_stored_path("data/audio/a.wav", str(source), target) == (
        target / "audio" / "a.wav"
    )
    nested = tmp_path / "foo" / "data"
    assert _confine_stored_path("foo/data/audio/a.wav", str(nested), target) == (
        target / "audio" / "a.wav"
    )


def test_restore_rebases_relative_data_dir_paths(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    settings = Settings(data_dir=Path("data"), engine="fake", allow_fake_engine=True)
    settings.ensure_dirs()
    _seed(settings)
    archive = tmp_path / "backup.tar.gz"
    create_backup(settings.data_dir, archive)

    target = tmp_path / "restored"
    restored = restore_backup(archive, target)
    assert restored["rewritten_paths"] >= 1
    with sqlite3.connect(target / "voxmancer.db") as connection:
        audio_path = connection.execute("SELECT path FROM audio_assets").fetchone()[0]
        artifact_paths = {
            row[0] for row in connection.execute("SELECT path FROM artifacts").fetchall()
        }
    assert Path(audio_path) == target / "audio" / "source.bin"
    assert Path(audio_path).is_file()
    assert all(Path(path).is_file() for path in artifact_paths)
    assert all(Path(path).is_relative_to(target) for path in artifact_paths)


def test_restore_rejects_an_external_absolute_path(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path, monkeypatch)
    _seed(settings)
    archive = tmp_path / "backup.tar.gz"
    create_backup(settings.data_dir, archive)

    def mutate(connection: sqlite3.Connection) -> None:
        connection.execute(
            "UPDATE audio_assets SET path = ? WHERE id = ?",
            ("/etc/passwd", "a" * 32),
        )

    _repack(archive, tmp_path / "evil.tar.gz", mutate_db=mutate)
    target = tmp_path / "restored"
    with pytest.raises(BackupError, match="outside the data directory"):
        restore_backup(tmp_path / "evil.tar.gz", target)
    assert not target.exists()


# --------------------------------------------------------------------------- #
# M7-R16: archive integrity
# --------------------------------------------------------------------------- #


def _write_tar(
    path: Path, entries: list[tuple[str, bytes | None]], *, symlink: str | None = None
) -> None:
    with tarfile.open(path, "w:gz", format=tarfile.PAX_FORMAT) as archive:
        for name, data in entries:
            info = tarfile.TarInfo(name)
            if data is None:
                info.type = tarfile.DIRTYPE
                info.mode = 0o700
                archive.addfile(info)
            else:
                info.size = len(data)
                info.mode = 0o600
                import io

                archive.addfile(info, io.BytesIO(data))
        if symlink is not None:
            info = tarfile.TarInfo("link")
            info.type = tarfile.SYMTYPE
            info.linkname = symlink
            archive.addfile(info)


def _manifest_for(paths: dict[str, bytes]) -> bytes:
    files = [
        {"path": name, "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        for name, data in paths.items()
    ]
    return json.dumps(
        {
            "schema": 1,
            "files": files,
            "total_bytes": sum(len(data) for data in paths.values()),
        }
    ).encode()


def test_verify_rejects_a_duplicate_archive_member(tmp_path: Path) -> None:
    payload = b"database"
    manifest = _manifest_for({"voxmancer.db": payload})
    archive = tmp_path / "duplicate.tar.gz"
    _write_tar(
        archive,
        [
            ("manifest.json", manifest),
            ("voxmancer.db", payload),
            ("voxmancer.db", payload),
        ],
    )
    with pytest.raises(BackupError, match="duplicate member"):
        verify_backup(archive)


def test_verify_rejects_a_duplicate_manifest_entry(tmp_path: Path) -> None:
    payload = b"database"
    manifest = json.loads(_manifest_for({"voxmancer.db": payload}))
    manifest["files"].append(dict(manifest["files"][0]))
    archive = tmp_path / "duplicate-entry.tar.gz"
    _write_tar(
        archive,
        [("manifest.json", json.dumps(manifest).encode()), ("voxmancer.db", payload)],
    )
    with pytest.raises(BackupError, match="duplicate file entry"):
        verify_backup(archive)


def test_verify_rejects_a_non_canonical_manifest_path(tmp_path: Path) -> None:
    payload = b"database"
    manifest = _manifest_for({"voxmancer.db": payload})
    data = json.loads(manifest)
    data["files"][0]["path"] = "./voxmancer.db"
    archive = tmp_path / "non-canonical.tar.gz"
    _write_tar(
        archive,
        [("manifest.json", json.dumps(data).encode()), ("voxmancer.db", payload)],
    )
    with pytest.raises(BackupError, match="non-canonical"):
        verify_backup(archive)


def test_verify_rejects_an_unexpected_member_type(tmp_path: Path) -> None:
    payload = b"database"
    archive = tmp_path / "symlink.tar.gz"
    _write_tar(
        archive,
        [("manifest.json", _manifest_for({"voxmancer.db": payload})), ("voxmancer.db", payload)],
        symlink="/etc/passwd",
    )
    with pytest.raises(BackupError, match="unsupported member type"):
        verify_backup(archive)


# --------------------------------------------------------------------------- #
# M7-R17: atomic restore
# --------------------------------------------------------------------------- #


def _repack(archive: Path, output: Path, mutate_db=None) -> None:
    """Rewrite an archive from its members so tests can tamper with the DB."""
    from voxmancer.backup import _write_archive

    staging = output.parent / f"repack-{output.stem}"
    staging.mkdir()
    with tarfile.open(archive, "r:gz") as source:
        source.extractall(staging)
        manifest = json.loads((staging / "manifest.json").read_text(encoding="utf-8"))
    if mutate_db is not None:
        with sqlite3.connect(staging / "voxmancer.db") as connection:
            mutate_db(connection)
            connection.commit()
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    for suffix in ("-wal", "-shm"):
        (staging / f"voxmancer.db{suffix}").unlink(missing_ok=True)
    for entry in manifest["files"]:
        path = staging / entry["path"]
        entry["size_bytes"] = path.stat().st_size
        entry["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest["total_bytes"] = sum(entry["size_bytes"] for entry in manifest["files"])
    (staging / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    _write_archive(staging, output)


def test_restore_into_an_existing_empty_directory_is_atomic(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path, monkeypatch)
    _seed(settings)
    archive = tmp_path / "backup.tar.gz"
    create_backup(settings.data_dir, archive)
    target = tmp_path / "restored"
    target.mkdir()
    restore_backup(archive, target)
    assert (target / "voxmancer.db").is_file()
    assert (target / "audio" / "source.bin").is_file()


def test_restore_failure_leaves_no_partial_destination(tmp_path: Path, monkeypatch) -> None:
    import voxmancer.backup as backup_module

    settings = _settings(tmp_path, monkeypatch)
    _seed(settings)
    archive = tmp_path / "backup.tar.gz"
    create_backup(settings.data_dir, archive)
    target = tmp_path / "restored"
    target.mkdir()

    def fail(db: Path, manifest: dict) -> None:
        raise BackupError("injected failure after extraction")

    monkeypatch.setattr(backup_module, "_verify_database", fail)
    with pytest.raises(BackupError, match="injected failure"):
        restore_backup(archive, target)
    assert target.is_dir() and not any(target.iterdir())
    assert not list(tmp_path.glob("voxmancer-restore-*"))


def test_restore_rejects_a_hash_mismatch_without_extracting(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path, monkeypatch)
    _seed(settings)
    archive = tmp_path / "backup.tar.gz"
    create_backup(settings.data_dir, archive)
    # Corrupt the database member while keeping the manifest hash.
    tampered = tmp_path / "tampered.tar.gz"
    with (
        tarfile.open(archive, "r:gz") as source,
        tarfile.open(tampered, "w:gz", format=tarfile.PAX_FORMAT) as destination,
    ):
        for member in source.getmembers():
            data = source.extractfile(member).read() if member.isfile() else None
            if member.name == "voxmancer.db" and data is not None:
                data = data + b"tampered"
                member.size = len(data)
            destination.addfile(member, None if data is None else __import__("io").BytesIO(data))
    target = tmp_path / "restored"
    with pytest.raises(BackupError, match="size mismatch"):
        restore_backup(tampered, target)
    assert not target.exists()


def test_backup_archive_has_no_sqlite_sidecars(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path, monkeypatch)
    _seed(settings)
    archive = tmp_path / "backup.tar.gz"
    create_backup(settings.data_dir, archive)
    with tarfile.open(archive, "r:gz") as handle:
        names = set(handle.getnames())
    assert "voxmancer.db-wal" not in names
    assert "voxmancer.db-shm" not in names
    verify_backup(archive, strict=True)
