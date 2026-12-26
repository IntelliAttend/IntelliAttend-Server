"""Examination paper PDF generations.

Revision ID: 0095_exam_paper_pdfs
Revises: 0094_exam_paper_reviews

Adds the version-specific PDF generation ledger. PDF bytes are stored through
the existing artifact ledger; this table records which artifact belongs to a
paper version, the generation revision and any failure, so history is never
overwritten. Every row carries ``institution_id`` and the same
``tenant_isolation`` RLS policy as ``0093``/``0094``.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0095_exam_paper_pdfs"
down_revision: str | None = "0094_exam_paper_reviews"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

USING = """
(current_setting('app.current_platform', true) = 'true'
 OR institution_id = current_setting('app.current_institution_id', true))
"""


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _indexes(table: str) -> set[str]:
    return {index["name"] for index in sa.inspect(op.get_bind()).get_indexes(table)}


def _policy(table: str, action: str) -> None:
    op.execute(
        f"""
        DO $$ BEGIN
          IF NOT EXISTS (
            SELECT 1 FROM pg_policy
            WHERE polrelid = 'public.{table}'::regclass AND polname = 'tenant_isolation'
          ) THEN
            CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING ({USING});
          END IF;
        END $$;
        """
        if action == "create"
        else f"DROP POLICY IF EXISTS tenant_isolation ON public.{table}"
    )


def _enable_rls(table: str) -> None:
    op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE ONLY public.{table} FORCE ROW LEVEL SECURITY")
    _policy(table, "create")


def _create_index(table: str, name: str, columns: list[str], *, unique: bool = False) -> None:
    if name not in _indexes(table):
        op.create_index(name, table, columns, unique=unique)


def upgrade() -> None:
    if "exam_paper_pdfs" not in _tables():
        op.create_table(
            "exam_paper_pdfs",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("paper_id", sa.String(36), nullable=False),
            sa.Column("version_id", sa.String(36), nullable=False),
            sa.Column("version_no", sa.Integer(), nullable=False),
            sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("artifact_id", sa.String(36), nullable=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="completed"),
            sa.Column("is_current", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("content_hash", sa.String(64), nullable=True),
            sa.Column("file_name", sa.String(255), nullable=True),
            sa.Column("page_count", sa.Integer(), nullable=True),
            sa.Column("size_bytes", sa.Integer(), nullable=True),
            sa.Column("generated_by", sa.String(128), nullable=True),
            sa.Column("generated_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("error_code", sa.String(64), nullable=True),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["institution_id"],
                ["institutions.id"],
                name="fk_exam_paper_pdfs_institution_id_institutions",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["paper_id"],
                ["exam_papers.id"],
                name="fk_exam_paper_pdfs_paper_id_exam_papers",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["version_id"],
                ["exam_paper_versions.id"],
                name="fk_exam_paper_pdfs_version_id_exam_paper_versions",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["artifact_id"],
                ["artifacts.id"],
                name="fk_exam_paper_pdfs_artifact_id_artifacts",
                ondelete="SET NULL",
            ),
            sa.ForeignKeyConstraint(
                ["generated_by"],
                ["users.id"],
                name="fk_exam_paper_pdfs_generated_by_users",
                ondelete="SET NULL",
            ),
            sa.UniqueConstraint(
                "paper_id", "version_id", "revision", name="uq_exam_paper_pdfs_revision"
            ),
            sa.CheckConstraint(
                "status IN ('completed', 'failed')", name="ck_exam_paper_pdfs_status"
            ),
            sa.CheckConstraint("revision >= 1", name="ck_exam_paper_pdfs_revision_no"),
        )

    _create_index(
        "exam_paper_pdfs", "ix_exam_paper_pdfs_tenant_paper", ["institution_id", "paper_id"]
    )
    _create_index(
        "exam_paper_pdfs",
        "ix_exam_paper_pdfs_tenant_version",
        ["institution_id", "version_id"],
    )
    _enable_rls("exam_paper_pdfs")


def downgrade() -> None:
    _policy("exam_paper_pdfs", "drop")
    op.drop_table("exam_paper_pdfs")
