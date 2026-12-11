"""m4.7 historical aggregates and audio access

Revision ID: b3f7c2a91e04
Revises: f679f2e146ce
Create Date: 2026-12-11 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b3f7c2a91e04"
down_revision: str | Sequence[str] | None = "f679f2e146ce"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the all-time aggregate tables and the audio access timestamp."""
    op.create_table(
        "job_aggregates",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("total_jobs", sa.Integer(), nullable=False),
        sa.Column("completed_jobs", sa.Integer(), nullable=False),
        sa.Column("failed_jobs", sa.Integer(), nullable=False),
        sa.Column("cancelled_jobs", sa.Integer(), nullable=False),
        sa.Column("audio_seconds", sa.Float(), nullable=False),
        sa.Column("inference_seconds", sa.Float(), nullable=False),
        sa.Column("rtf_sum", sa.Float(), nullable=False),
        sa.Column("rtf_count", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    # Seed the single counter row so a fresh database reads zeros immediately.
    op.execute(
        """
        INSERT INTO job_aggregates
            (id, total_jobs, completed_jobs, failed_jobs, cancelled_jobs,
             audio_seconds, inference_seconds, rtf_sum, rtf_count, updated_at)
        VALUES (1, 0, 0, 0, 0, 0.0, 0.0, 0.0, 0, NULL)
        """
    )

    op.create_table(
        "job_stat_events",
        sa.Column("job_id", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("counted_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("job_id"),
    )
    with op.batch_alter_table("job_stat_events", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_job_stat_events_counted_at"), ["counted_at"], unique=False
        )

    with op.batch_alter_table("audio_assets", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("last_accessed_at", sa.DateTime(timezone=True), nullable=True)
        )


def downgrade() -> None:
    """Remove the aggregate tables and the audio access timestamp."""
    with op.batch_alter_table("audio_assets", schema=None) as batch_op:
        batch_op.drop_column("last_accessed_at")

    with op.batch_alter_table("job_stat_events", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_job_stat_events_counted_at"))

    op.drop_table("job_stat_events")
    op.drop_table("job_aggregates")
