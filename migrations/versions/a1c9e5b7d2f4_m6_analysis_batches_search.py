"""m6 analysis, batches, templates and FTS5 search

Revision ID: a1c9e5b7d2f4
Revises: b3f7c2a91e04
Create Date: 2026-12-11 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a1c9e5b7d2f4"
down_revision: str | Sequence[str] | None = "b3f7c2a91e04"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "batches",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("total_jobs", sa.Integer(), nullable=False),
        sa.Column("queued_jobs", sa.Integer(), nullable=False),
        sa.Column("running_jobs", sa.Integer(), nullable=False),
        sa.Column("completed_jobs", sa.Integer(), nullable=False),
        sa.Column("failed_jobs", sa.Integer(), nullable=False),
        sa.Column("cancelled_jobs", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("batches", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_batches_status"), ["status"], unique=False)

    with op.batch_alter_table("jobs", recreate="always") as batch_op:
        batch_op.alter_column("audio_id", existing_type=sa.String(length=32), nullable=True)
        batch_op.add_column(
            sa.Column("source", sa.String(length=16), nullable=False, server_default="file")
        )
        batch_op.add_column(sa.Column("batch_id", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("integrity_json", sa.Text(), nullable=True))
        batch_op.create_index(batch_op.f("ix_jobs_batch_id"), ["batch_id"], unique=False)
        batch_op.create_foreign_key(
            "fk_jobs_batch_id_batches",
            "batches",
            ["batch_id"],
            ["id"],
            ondelete="SET NULL",
        )

    op.create_table(
        "analysis_jobs",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("job_id", sa.String(length=32), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("profile", sa.String(length=32), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("progress", sa.Integer(), nullable=False),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column("config_json", sa.Text(), nullable=False),
        sa.Column("result_json", sa.Text(), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("analysis_jobs", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_analysis_jobs_job_id"), ["job_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_analysis_jobs_kind"), ["kind"], unique=False)
        batch_op.create_index(batch_op.f("ix_analysis_jobs_status"), ["status"], unique=False)

    op.create_table(
        "export_templates",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.String(length=255), nullable=True),
        sa.Column("format", sa.String(length=16), nullable=False),
        sa.Column("definition_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("export_templates", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_export_templates_name"), ["name"], unique=True
        )

    # Full-text index over the effective transcript text. Both columns are
    # indexed so an edit does not destroy the original ASR text. If this SQLite
    # build lacks FTS5 the migration continues and the application starts in the
    # declared ``LIKE`` mode instead of failing to boot.
    try:
        op.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS segments_fts USING fts5(
                text_raw,
                text_edited,
                content='segments',
                content_rowid='id',
                tokenize='unicode61 remove_diacritics 2'
            )
            """
        )
        op.execute(
            """
            CREATE TRIGGER IF NOT EXISTS segments_fts_ai AFTER INSERT ON segments BEGIN
                INSERT INTO segments_fts(rowid, text_raw, text_edited)
                VALUES (new.id, new.text_raw, new.text_edited);
            END
            """
        )
        op.execute(
            """
            CREATE TRIGGER IF NOT EXISTS segments_fts_ad AFTER DELETE ON segments BEGIN
                INSERT INTO segments_fts(segments_fts, rowid, text_raw, text_edited)
                VALUES('delete', old.id, old.text_raw, old.text_edited);
            END
            """
        )
        op.execute(
            """
            CREATE TRIGGER IF NOT EXISTS segments_fts_au AFTER UPDATE ON segments BEGIN
                INSERT INTO segments_fts(segments_fts, rowid, text_raw, text_edited)
                VALUES('delete', old.id, old.text_raw, old.text_edited);
                INSERT INTO segments_fts(rowid, text_raw, text_edited)
                VALUES (new.id, new.text_raw, new.text_edited);
            END
            """
        )
        op.execute("INSERT INTO segments_fts(segments_fts) VALUES('rebuild')")
    except sa.exc.SQLAlchemyError:
        pass


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS segments_fts_au")
    op.execute("DROP TRIGGER IF EXISTS segments_fts_ad")
    op.execute("DROP TRIGGER IF EXISTS segments_fts_ai")
    op.execute("DROP TABLE IF EXISTS segments_fts")

    with op.batch_alter_table("export_templates", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_export_templates_name"))
    op.drop_table("export_templates")

    with op.batch_alter_table("analysis_jobs", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_analysis_jobs_status"))
        batch_op.drop_index(batch_op.f("ix_analysis_jobs_kind"))
        batch_op.drop_index(batch_op.f("ix_analysis_jobs_job_id"))
    op.drop_table("analysis_jobs")

    # Materialized live sessions have no audio; a pre-M6 schema cannot store
    # them, so the downgrade removes those rows explicitly.
    op.execute("DELETE FROM jobs WHERE source = 'live'")
    with op.batch_alter_table("jobs", recreate="always") as batch_op:
        batch_op.drop_constraint("fk_jobs_batch_id_batches", type_="foreignkey")
        batch_op.drop_index(batch_op.f("ix_jobs_batch_id"))
        batch_op.drop_column("integrity_json")
        batch_op.drop_column("batch_id")
        batch_op.drop_column("source")
        batch_op.alter_column("audio_id", existing_type=sa.String(length=32), nullable=False)

    with op.batch_alter_table("batches", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_batches_status"))
    op.drop_table("batches")
