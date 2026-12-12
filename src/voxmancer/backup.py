"""Consistent backup, verification and restore for a Voxmancer data directory.

The alpha default is a **stopped-service** backup: the instance lock is
acquired for the duration, so a running scheduler refuses the operation. SQLite
is copied with its online backup API (WAL included), then the audio, artifact
and work directories are copied and every file is hashed into a manifest.

A backup is sensitive: it contains the database (transcripts, API key hashes),
audio and derived artifacts. The archive is created with mode ``0600`` and must
never be published. Model weights are not included; they are reproducible from
the manifests in ``deploy/models/manifests``.

Restore only works on a missing or empty target directory. It rewrites the
absolute audio/artifact paths stored in SQLite to the new data directory, checks
the manifest hashes, ``PRAGMA integrity_check``, foreign keys and the FTS5
index, and verifies that every referenced file exists.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path, PurePosixPath
from typing import Any

from voxmancer.instance_lock import AlreadyRunning, InstanceLock

SCHEMA = 1
MANIFEST = "manifest.json"
DB_NAME = "voxmancer.db"
DATA_DIRS = ("audio", "artifacts", "work")
EXCLUDED = ("tmp", ".scheduler.lock", "voxmancer.db-wal", "voxmancer.db-shm")


class BackupError(RuntimeError):
    pass


def _package_version() -> str:
    try:
        return version("voxmancer")
    except PackageNotFoundError:
        return "0.0.0+source"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _utcnow() -> str:
    return datetime.now(UTC).isoformat()


def _revision(db: Path) -> str | None:
    try:
        with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as connection:
            row = connection.execute("SELECT version_num FROM alembic_version").fetchone()
    except sqlite3.DatabaseError:
        return None
    return str(row[0]) if row else None


def _copy_sqlite(source: Path, destination: Path) -> None:
    if not source.is_file():
        raise BackupError(f"the database does not exist: {source}")
    try:
        with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as src:
            with sqlite3.connect(destination) as dst:
                src.backup(dst)
                result = dst.execute("PRAGMA integrity_check").fetchone()
                if not result or result[0] != "ok":
                    raise BackupError("the SQLite backup failed its integrity check")
    except sqlite3.DatabaseError as exc:
        raise BackupError(f"cannot copy the database: {exc}") from exc


def _reject_symlinks(root: Path) -> None:
    for path in root.rglob("*"):
        if path.is_symlink():
            raise BackupError(f"refusing to follow a symlink inside the data directory: {path}")


def _copy_tree(source: Path, destination: Path) -> None:
    if not source.is_dir():
        return
    _reject_symlinks(source)
    shutil.copytree(source, destination, symlinks=False)


def _file_entries(root: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        if relative == MANIFEST:
            continue
        entries.append(
            {
                "path": relative,
                "size_bytes": path.stat().st_size,
                "sha256": _sha256(path),
            }
        )
    return entries


def _write_manifest(staging: Path, manifest: dict[str, Any]) -> None:
    payload = json.dumps(manifest, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    path = staging / MANIFEST
    path.write_text(payload, encoding="utf-8")
    path.chmod(0o600)


def _write_archive(staging: Path, output: Path) -> None:
    """Write a deterministic tar.gz with fixed ownership and mtimes."""
    try:
        descriptor = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise BackupError(f"refusing to overwrite an existing backup: {output}") from exc
    with os.fdopen(descriptor, "wb") as raw:
        with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode="w", format=tarfile.PAX_FORMAT) as archive:
                for path in sorted(staging.rglob("*")):
                    relative = path.relative_to(staging).as_posix()
                    info = tarfile.TarInfo(relative)
                    info.mtime = 0
                    info.uid = info.gid = 0
                    info.uname = info.gname = ""
                    if path.is_dir():
                        info.type = tarfile.DIRTYPE
                        info.mode = 0o700
                        archive.addfile(info)
                    else:
                        info.type = tarfile.REGTYPE
                        info.mode = 0o600
                        info.size = path.stat().st_size
                        with path.open("rb") as handle:
                            archive.addfile(info, handle)


def _safe_member(name: str) -> PurePosixPath:
    path = PurePosixPath(name)
    if path.is_absolute() or any(part in ("", "..") for part in path.parts):
        raise BackupError(f"unsafe path in the backup archive: {name!r}")
    return path


def _read_manifest(archive_path: Path) -> tuple[dict[str, Any], tarfile.TarFile]:
    if not archive_path.is_file():
        raise BackupError(f"the backup does not exist: {archive_path}")
    try:
        archive = tarfile.open(archive_path, "r:gz")
    except (OSError, tarfile.TarError) as exc:
        raise BackupError(f"cannot open the backup: {exc}") from exc
    try:
        member = archive.getmember(MANIFEST)
    except KeyError as exc:
        archive.close()
        raise BackupError("the backup has no manifest.json") from exc
    try:
        handle = archive.extractfile(member)
        if handle is None:
            raise BackupError("the manifest is not a regular file")
        manifest = json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        archive.close()
        raise BackupError(f"cannot read the manifest: {exc}") from exc
    if not isinstance(manifest, dict) or manifest.get("schema") != SCHEMA:
        archive.close()
        raise BackupError("unsupported backup manifest schema")
    return manifest, archive


def create_backup(
    data_dir: Path,
    output: Path,
    *,
    config: Path | None = None,
) -> dict[str, Any]:
    """Create a consistent stopped-service backup and return its report."""
    data_dir = data_dir.resolve()
    output = output.resolve()
    if not data_dir.is_dir():
        raise BackupError(f"the data directory does not exist: {data_dir}")
    if output.exists():
        raise BackupError(f"refusing to overwrite an existing backup: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)

    lock = InstanceLock(data_dir / ".scheduler.lock")
    try:
        lock.acquire()
    except AlreadyRunning as exc:
        raise BackupError(
            "the scheduler is running; stop the service before taking a backup"
        ) from exc
    try:
        staging = Path(tempfile.mkdtemp(prefix="voxmancer-backup-", dir=str(output.parent)))
        try:
            staging.chmod(0o700)
            _copy_sqlite(data_dir / DB_NAME, staging / DB_NAME)
            for name in DATA_DIRS:
                _copy_tree(data_dir / name, staging / name)
            if config is not None:
                if not config.is_file():
                    raise BackupError(f"the configuration file does not exist: {config}")
                target = staging / "config" / config.name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(config, target)
                target.chmod(0o600)
            entries = _file_entries(staging)
            manifest: dict[str, Any] = {
                "schema": SCHEMA,
                "created_at": _utcnow(),
                "package_version": _package_version(),
                "schema_revision": _revision(staging / DB_NAME),
                "source_data_dir": str(data_dir),
                "included": [DB_NAME, *DATA_DIRS],
                "excluded": list(EXCLUDED),
                "config_included": config is not None,
                "sensitive": True,
                "files": entries,
                "total_bytes": sum(int(entry["size_bytes"]) for entry in entries),
            }
            _write_manifest(staging, manifest)
            _write_archive(staging, output)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    finally:
        lock.release()

    report = {
        "archive": str(output),
        "sha256": _sha256(output),
        "size_bytes": output.stat().st_size,
        "files": len(manifest["files"]),
        "schema_revision": manifest["schema_revision"],
        "package_version": manifest["package_version"],
        "created_at": manifest["created_at"],
    }
    return report


def verify_backup(archive_path: Path, *, strict: bool = True) -> dict[str, Any]:
    """Verify the manifest and every member hash without extracting files."""
    manifest, archive = _read_manifest(archive_path)
    try:
        entries = manifest.get("files")
        if not isinstance(entries, list) or not entries:
            raise BackupError("the manifest has no file list")
        seen: set[str] = set()
        for entry in entries:
            if not isinstance(entry, dict):
                raise BackupError("invalid file entry in the manifest")
            name = str(entry.get("path"))
            _safe_member(name)
            seen.add(name)
            try:
                member = archive.getmember(name)
            except KeyError as exc:
                raise BackupError(f"missing file in the archive: {name}") from exc
            if not member.isfile():
                raise BackupError(f"not a regular file in the archive: {name}")
            handle = archive.extractfile(member)
            if handle is None:
                raise BackupError(f"cannot read {name} from the archive")
            digest = hashlib.sha256()
            size = 0
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
                size += len(chunk)
            if size != int(entry.get("size_bytes", -1)):
                raise BackupError(f"size mismatch for {name}")
            if digest.hexdigest() != entry.get("sha256"):
                raise BackupError(f"hash mismatch for {name}")
        if strict:
            for member in archive.getmembers():
                _safe_member(member.name)
                if member.name == MANIFEST or member.isdir():
                    continue
                if member.name not in seen:
                    raise BackupError(
                        f"file is present but not listed in the manifest: {member.name}"
                    )
    finally:
        archive.close()
    return {
        "archive": str(archive_path),
        "files": len(manifest["files"]),
        "schema_revision": manifest.get("schema_revision"),
        "package_version": manifest.get("package_version"),
        "created_at": manifest.get("created_at"),
    }


def _extract(archive_path: Path, destination: Path) -> None:
    _, archive = _read_manifest(archive_path)
    try:
        for member in archive.getmembers():
            relative = _safe_member(member.name)
            target = destination.joinpath(*relative.parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                target.chmod(0o700)
                continue
            if not member.isfile():
                raise BackupError(f"unsupported member type in the backup: {member.name}")
            target.parent.mkdir(parents=True, exist_ok=True)
            handle = archive.extractfile(member)
            if handle is None:
                raise BackupError(f"cannot read {member.name} from the archive")
            with target.open("wb") as output:
                shutil.copyfileobj(handle, output)
            target.chmod(0o600)
    finally:
        archive.close()


def _verify_database(db: Path, manifest: dict[str, Any]) -> None:
    # FTS5 integrity-check is a command, not a read, so this connection is
    # read-write. It does not modify the content tables.
    with sqlite3.connect(db) as connection:
        integrity = connection.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise BackupError("the restored SQLite database failed integrity_check")
        foreign = connection.execute("PRAGMA foreign_key_check").fetchall()
        if foreign:
            raise BackupError(f"the restored SQLite database has {len(foreign)} foreign-key errors")
        revision = connection.execute("SELECT version_num FROM alembic_version").fetchone()
        if revision is None:
            raise BackupError("the restored database has no schema revision")
        if manifest.get("schema_revision") and str(revision[0]) != manifest["schema_revision"]:
            raise BackupError("the restored schema revision does not match the manifest")
        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        if "segments_fts" in tables:
            try:
                connection.execute(
                    "INSERT INTO segments_fts(segments_fts) VALUES('integrity-check')"
                )
            except sqlite3.DatabaseError as exc:
                raise BackupError(f"the FTS5 index failed its integrity check: {exc}") from exc


def _rewrite_paths(db: Path, source: str, target: Path) -> int:
    """Point stored absolute paths at the restored data directory."""
    new_prefix = str(target)
    changed = 0
    with sqlite3.connect(db) as connection:
        for table, column in (("audio_assets", "path"), ("artifacts", "path")):
            rows = connection.execute(
                f"SELECT rowid, {column} FROM {table} WHERE {column} != ''"
            ).fetchall()
            for rowid, value in rows:
                text = str(value)
                if source and text.startswith(source):
                    replacement = new_prefix + text[len(source) :]
                else:
                    replacement = text
                    candidate = Path(text)
                    if not candidate.is_absolute():
                        replacement = str(target / candidate)
                if replacement != text:
                    connection.execute(
                        f"UPDATE {table} SET {column} = ? WHERE rowid = ?",
                        (replacement, rowid),
                    )
                    changed += 1
        connection.commit()
    return changed


def _check_referenced_files(db: Path, staging: Path, target: Path) -> None:
    missing: list[str] = []
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as connection:
        for table, column in (("audio_assets", "path"), ("artifacts", "path")):
            for (value,) in connection.execute(
                f"SELECT {column} FROM {table} WHERE {column} != ''"
            ).fetchall():
                path = Path(str(value))
                if not path.is_absolute():
                    path = staging / path
                elif path.is_relative_to(target):
                    path = staging / path.relative_to(target)
                if not path.is_file():
                    missing.append(f"{table}: {value}")
    if missing:
        sample = "\n".join(missing[:10])
        raise BackupError(f"{len(missing)} referenced file(s) are missing after restore:\n{sample}")


def restore_backup(archive_path: Path, target: Path) -> dict[str, Any]:
    """Restore into a missing or empty directory after full verification."""
    target = target.resolve()
    if target.exists():
        if not target.is_dir() or any(target.iterdir()):
            raise BackupError(f"the restore target is not empty: {target}")
    verify_backup(archive_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    manifest, _ = _read_manifest(archive_path)
    staging = Path(tempfile.mkdtemp(prefix="voxmancer-restore-", dir=str(target.parent)))
    try:
        staging.chmod(0o700)
        _extract(archive_path, staging)
        db = staging / DB_NAME
        if not db.is_file():
            raise BackupError("the backup has no database")
        _verify_database(db, manifest)
        changed = _rewrite_paths(db, str(manifest.get("source_data_dir") or ""), target)
        _check_referenced_files(db, staging, target)
        if target.exists():
            for entry in staging.iterdir():
                shutil.move(str(entry), str(target / entry.name))
            staging.rmdir()
        else:
            os.replace(staging, target)
        target.chmod(0o700)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
    return {
        "target": str(target),
        "files": len(manifest["files"]),
        "schema_revision": manifest.get("schema_revision"),
        "package_version": manifest.get("package_version"),
        "rewritten_paths": changed,
    }
