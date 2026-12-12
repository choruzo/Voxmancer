"""Database engine and session helpers."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.resources import files
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from voxmancer.models_db import Base
from voxmancer.settings import Settings

_REPO_ROOT = Path(__file__).resolve().parents[2]


def create_engine(settings: Settings) -> AsyncEngine:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    engine = create_async_engine(settings.database_url, future=True)

    @event.listens_for(engine.sync_engine, "connect")
    def _sqlite_pragmas(dbapi_connection: object, _record: object) -> None:
        cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()

    return engine


def create_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def init_db(engine: AsyncEngine) -> None:
    """Create the schema directly. Test mode only; production uses Alembic."""
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)


@asynccontextmanager
async def session_scope(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    async with sessionmaker() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def _find_alembic_ini(settings: Settings | None) -> Path:
    candidates: list[Path] = []
    if settings is not None and settings.alembic_ini is not None:
        candidates.append(settings.alembic_ini)
    env = os.environ.get("VOXMANCER_ALEMBIC_INI")
    if env:
        candidates.append(Path(env))
    candidates.append(Path.cwd() / "alembic.ini")
    candidates.append(_REPO_ROOT / "alembic.ini")
    try:
        candidates.append(Path(str(files("voxmancer") / "alembic.ini")))
    except Exception:  # pragma: no cover - importlib/package edge cases
        pass
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise RuntimeError(
        "cannot locate alembic.ini; use the packaged 'voxmancer db upgrade' "
        "command, start Voxmancer from the project root, or set "
        "VOXMANCER_ALEMBIC_INI"
    )


def alembic_config(settings: Settings | None = None) -> Config:
    """Alembic config for the checkout or the installed wheel."""
    return Config(str(_find_alembic_ini(settings)))


def expected_revisions(settings: Settings | None = None) -> tuple[str, ...]:
    """Return the migration head(s) that the running code expects."""
    config = alembic_config(settings)
    script = ScriptDirectory.from_config(config)
    heads = tuple(script.get_heads())
    if not heads:
        raise RuntimeError("no Alembic revisions found; the migrations directory is incomplete")
    return heads


async def require_schema(engine: AsyncEngine, settings: Settings | None = None) -> None:
    """Refuse to start on a missing or outdated schema.

    The service never migrates automatically: an operator must run
    ``alembic upgrade head``. The error names both revisions so the action is
    unambiguous.
    """
    async with engine.connect() as connection:
        found = await connection.scalar(
            text("SELECT name FROM sqlite_master WHERE type='table' AND name='alembic_version'")
        )
        current: str | None = None
        if found:
            current = await connection.scalar(text("SELECT version_num FROM alembic_version"))

    if not found or current is None:
        raise RuntimeError(
            "database schema is not migrated; run 'alembic upgrade head' before starting"
        )

    expected = expected_revisions(settings)
    if current not in expected:
        raise RuntimeError(
            f"database schema revision '{current}' is not supported by this build; "
            f"expected {', '.join(expected)}. Run 'alembic upgrade head' (or downgrade) "
            "before starting; Voxmancer never modifies the schema automatically"
        )
