from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from voxmancer.api.app import create_app
from voxmancer.settings import Settings

ROOT = Path(__file__).resolve().parents[2]


def _alembic(data_dir: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, VOXMANCER_DATA_DIR=str(data_dir))
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_upgrade_preserves_duplicate_recovery_events(tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    first = _alembic(data, "upgrade", "d91037c3549a")
    assert first.returncode == 0, first.stderr

    db = data / "voxmancer.db"
    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT INTO audio_assets "
            "(id, sha256, path, size_bytes, duration_s, sample_rate, channels, created_at) "
            "VALUES ('a1','x','',1,1.0,16000,1,'2026-01-01T00:00:00')"
        )
        conn.execute(
            "INSERT INTO jobs "
            "(id, audio_id, status, engine_id, model_id, language, transcript_mode, "
            "word_timestamps, options_json, priority, progress, cancel_requested, "
            "result_expired, created_at, queued_at) "
            "VALUES ('j1','a1','failed','fake','m','es','verbatim',1,'{}',0,0,0,0,"
            "'2026-01-01T00:00:00','2026-01-01T00:00:00')"
        )
        conn.execute(
            "INSERT INTO job_events (job_id, seq, ts, type, payload_json) "
            "VALUES ('j1',1,'2026-01-01T00:00:00','recovered_failed','{}')"
        )
        conn.execute(
            "INSERT INTO job_events (job_id, seq, ts, type, payload_json) "
            "VALUES ('j1',1,'2026-01-01T00:00:01','recovered_failed','{}')"
        )
        conn.commit()

    second = _alembic(data, "upgrade", "head")
    assert second.returncode == 0, second.stderr

    with sqlite3.connect(db) as conn:
        rows = conn.execute("SELECT seq FROM job_events WHERE job_id='j1' ORDER BY seq").fetchall()
        columns = {row[1] for row in conn.execute("PRAGMA table_info(jobs)")}
    assert [row[0] for row in rows] == [1, 2]
    assert {"engine_version", "device", "language_detected", "word_resolution_ms"} <= columns


def _settings(data: Path) -> Settings:
    return Settings(
        data_dir=data,
        engine="fake",
        allow_fake_engine=True,
        host="127.0.0.1",
        test_mode=False,
    )


def test_startup_accepts_the_expected_head(tmp_path: Path) -> None:
    data = tmp_path / "data"
    upgraded = _alembic(data, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr

    with TestClient(create_app(_settings(data))) as client:
        assert client.get("/health").status_code == 200


def test_startup_rejects_an_outdated_schema(tmp_path: Path) -> None:
    data = tmp_path / "data"
    old = _alembic(data, "upgrade", "d91037c3549a")
    assert old.returncode == 0, old.stderr

    with pytest.raises(RuntimeError, match="not supported"):
        with TestClient(create_app(_settings(data))):
            pass


def test_startup_rejects_an_unknown_revision(tmp_path: Path) -> None:
    data = tmp_path / "data"
    upgraded = _alembic(data, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    with sqlite3.connect(data / "voxmancer.db") as conn:
        conn.execute("UPDATE alembic_version SET version_num='deadbeef'")
        conn.commit()

    with pytest.raises(RuntimeError, match="deadbeef"):
        with TestClient(create_app(_settings(data))):
            pass


def test_m6_upgrade_adds_columns_tables_and_fts(tmp_path: Path) -> None:
    data = tmp_path / "data"
    upgraded = _alembic(data, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    with sqlite3.connect(data / "voxmancer.db") as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(jobs)")}
        assert {"source", "batch_id", "integrity_json"} <= columns
        audio_id = [row for row in conn.execute("PRAGMA table_info(jobs)") if row[1] == "audio_id"]
        assert audio_id and audio_id[0][3] == 0  # nullable
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {"analysis_jobs", "batches", "export_templates", "segments_fts"} <= tables


def test_m6_7_upgrade_adds_hardening_columns_and_active_index(tmp_path: Path) -> None:
    data = tmp_path / "data"
    upgraded = _alembic(data, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    with sqlite3.connect(data / "voxmancer.db") as conn:
        analysis_columns = {row[1] for row in conn.execute("PRAGMA table_info(analysis_jobs)")}
        assert {"source_revision", "source_sha256", "stale"} <= analysis_columns
        job_columns = {row[1] for row in conn.execute("PRAGMA table_info(jobs)")}
        assert "live_session_id" in job_columns
        indexes = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")
        }
        assert "uq_analysis_active" in indexes
        assert "uq_jobs_live_session_id" in indexes


def test_m6_downgrade_roundtrip(tmp_path: Path) -> None:
    data = tmp_path / "data"
    assert _alembic(data, "upgrade", "head").returncode == 0
    downgraded = _alembic(data, "downgrade", "b3f7c2a91e04")
    assert downgraded.returncode == 0, downgraded.stderr
    with sqlite3.connect(data / "voxmancer.db") as conn:
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert "analysis_jobs" not in tables
        columns = {row[1] for row in conn.execute("PRAGMA table_info(jobs)")}
        assert "source" not in columns
    assert _alembic(data, "upgrade", "head").returncode == 0
