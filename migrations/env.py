from __future__ import annotations

import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voxmancer.models_db import Base  # noqa: E402
from voxmancer.settings import Settings  # noqa: E402

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

settings = Settings()
settings.ensure_dirs()
config.set_main_option("sqlalchemy.url", settings.sync_database_url)

target_metadata = Base.metadata

# The FTS5 index is a virtual table created and dropped with raw SQL by the M6
# migration ``a1c9e5b7d2f4`` (see ``voxmancer.search``). SQLite materialises five
# physical objects for it: the virtual table itself plus its shadow tables
# (``_data``, ``_idx``, ``_docsize``, ``_config``). None of them is a SQLAlchemy
# model, so autogenerate would otherwise propose a destructive ``DROP TABLE``.
# They are intentionally absent from the ORM metadata and are managed only by
# that migration; excluding exactly these names keeps real schema drift visible.
FTS5_MANAGED_TABLES = frozenset(
    {
        "segments_fts",
        "segments_fts_data",
        "segments_fts_idx",
        "segments_fts_docsize",
        "segments_fts_config",
    }
)


def include_object(
    obj: object,
    name: str | None,
    type_: str,
    reflected: bool,
    compare_to: object,
) -> bool:
    if type_ == "table" and name in FTS5_MANAGED_TABLES:
        return False
    return True


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,
            include_object=include_object,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
