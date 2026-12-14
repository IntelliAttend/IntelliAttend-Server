"""Examination paper review: review threads and comments.

Revision ID: 0094_exam_paper_reviews
Revises: 0093_examination_management

Adds the Exam Branch review surface for submitted papers. Review metadata and
comments live in their own tables and reference a paper version — the
submitted snapshot (``exam_paper_submissions``) and the version rows stay
immutable. A ``changes_requested`` status is only a request: it never unlocks
or rewrites a submitted version.

Every table carries ``institution_id`` and the same ``tenant_isolation``
row-level-security policy used by ``0093``. No existing table is altered.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0094_exam_paper_reviews"
down_revision: str | None = "0093_examination_management"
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
    tables = _tables()

    if "exam_paper_reviews" not in tables:
        op.create_table(
            "exam_paper_reviews",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("paper_id", sa.String(36), nullable=False),
            sa.Column("version_id", sa.String(36), nullable=False),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("overall_comment", sa.Text(), nullable=True),
            sa.Column("reviewed_by", sa.String(128), nullable=True),
            sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("returned_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["institution_id"],
                ["institutions.id"],
                name="fk_exam_paper_reviews_institution_id_institutions",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["paper_id"],
                ["exam_papers.id"],
                name="fk_exam_paper_reviews_paper_id_exam_papers",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["version_id"],
                ["exam_paper_versions.id"],
                name="fk_exam_paper_reviews_version_id_exam_paper_versions",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["reviewed_by"],
                ["users.id"],
                name="fk_exam_paper_reviews_reviewed_by_users",
                ondelete="SET NULL",
            ),
            sa.UniqueConstraint("version_id", name="uq_exam_paper_reviews_version"),
            sa.CheckConstraint(
                "status IN ('pending', 'in_review', 'reviewed', 'changes_requested')",
                name="ck_exam_paper_reviews_status",
            ),
        )

    _create_index(
        "exam_paper_reviews", "ix_exam_paper_reviews_tenant_paper", ["institution_id", "paper_id"]
    )
    _create_index(
        "exam_paper_reviews", "ix_exam_paper_reviews_tenant_status", ["institution_id", "status"]
    )

    if "exam_paper_review_comments" not in tables:
        op.create_table(
            "exam_paper_review_comments",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("review_id", sa.String(36), nullable=False),
            sa.Column("section_id", sa.String(36), nullable=True),
            sa.Column("question_id", sa.String(36), nullable=True),
            sa.Column("author_id", sa.String(128), nullable=True),
            sa.Column("body", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["institution_id"],
                ["institutions.id"],
                name="fk_exam_paper_review_comments_institution_id_institutions",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["review_id"],
                ["exam_paper_reviews.id"],
                name="fk_exam_paper_review_comments_review_id_exam_paper_reviews",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["author_id"],
                ["users.id"],
                name="fk_exam_paper_review_comments_author_id_users",
                ondelete="SET NULL",
            ),
        )

    _create_index(
        "exam_paper_review_comments",
        "ix_exam_paper_review_comments_review",
        ["review_id", "created_at"],
    )
    _create_index(
        "exam_paper_review_comments",
        "ix_exam_paper_review_comments_tenant",
        ["institution_id"],
    )

    for table in ("exam_paper_reviews", "exam_paper_review_comments"):
        _enable_rls(table)


def downgrade() -> None:
    for table in ("exam_paper_review_comments", "exam_paper_reviews"):
        _policy(table, "drop")
        op.drop_table(table)
