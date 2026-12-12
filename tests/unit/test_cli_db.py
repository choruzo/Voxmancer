from __future__ import annotations

import sqlite3

from voxmancer.cli import main
from voxmancer.settings import Settings


def test_db_upgrade_and_current_work_from_a_clean_data_dir(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("VOXMANCER_DATA_DIR", str(tmp_path / "data"))
    assert main(["db", "upgrade"]) == 0
    database = tmp_path / "data" / "voxmancer.db"
    assert database.is_file()
    with sqlite3.connect(database) as connection:
        revision = connection.execute("select version_num from alembic_version").fetchone()
    assert revision == ("c4d8f1a2b3e5",)
    assert main(["db", "current"]) == 0
    assert Settings(data_dir=tmp_path / "data").sync_database_url.endswith("voxmancer.db")


def test_version_is_reported() -> None:
    from voxmancer.cli import _package_version

    assert _package_version()
