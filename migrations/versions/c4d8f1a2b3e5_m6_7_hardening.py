"""M6.7 hardening: analysis admission, stale markers and live idempotency

Revision ID: c4d8f1a2b3e5
Revises: a1c9e5b7d2f4
Create Date: 2026-12-12 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c4d8f1a2b3e5"
down_revision: str | Sequence[str] | None = "a1c9e5b7d2f4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("analysis_jobs", recreate="always") as batch_op:
        batch_op.add_column(sa.Column("source_revision", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("source_sha256", sa.String(length=64), nullable=True))
        batch_op.add_column(
            sa.Column("stale", sa.Boolean(), nullable=False, server_default=sa.text("0"))
        )

    # A single active analysis per (source, kind, profile) is enforced by the
    # database, not only by an application check that could race between two
    # concurrent requests. ``COALESCE`` folds the nullable profile into one key;
    # SQLite treats NULLs as distinct in a plain unique index, so the expression
    # is required.
    op.execute(
        """
        CREATE UNIQUE INDEX uq_analysis_active
        ON analysis_jobs(job_id, kind, COALESCE(profile, ''))
        WHERE status IN ('queued', 'running')
        """
    )
    op.create_index(
        "ix_analysis_jobs_kind_status",
        "analysis_jobs",
        ["kind", "status"],
        unique=False,
    )

    with op.batch_alter_table("jobs", recreate="always") as batch_op:
        batch_op.add_column(sa.Column("live_session_id", sa.String(length=64), nullable=True))
        batch_op.create_index(
            "uq_jobs_live_session_id",
            ["live_session_id"],
            unique=True,
        )


def downgrade() -> None:
    with op.batch_alter_table("jobs", recreate="always") as batch_op:
        batch_op.drop_index("uq_jobs_live_session_id")
        batch_op.drop_column("live_session_id")

    op.drop_index("ix_analysis_jobs_kind_status", table_name="analysis_jobs")
    op.execute("DROP INDEX IF EXISTS uq_analysis_active")

    with op.batch_alter_table("analysis_jobs", recreate="always") as batch_op:
        batch_op.drop_column("stale")
        batch_op.drop_column("source_sha256")
        batch_op.drop_column("source_revision")
