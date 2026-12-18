"""Archive/Trash lifecycle columns for templates and papers.

Revision ID: 0096_exam_lifecycle
Revises: 0095_exam_paper_pdfs

Adds soft-delete ("Trash") bookkeeping to ``exam_templates`` and
``exam_papers``: ``deleted_at`` marks the row as trashed, ``purge_after`` is
the earliest instant it may be permanently removed and ``retention_days``
records the chosen grace period (15 or 30). Archive already uses the existing
``status`` column; nothing is hard-deleted by this migration and existing rows
keep working with NULL values.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0096_exam_lifecycle"
down_revision: str | None = "0095_exam_paper_pdfs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def _indexes(table: str) -> set[str]:
    return {index["name"] for index in sa.inspect(op.get_bind()).get_indexes(table)}


def _add_lifecycle_columns(table: str) -> None:
    existing = _columns(table)
    if "deleted_at" not in existing:
        op.add_column(
            table, sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True)
        )
    if "purge_after" not in existing:
        op.add_column(
            table, sa.Column("purge_after", sa.DateTime(timezone=True), nullable=True)
        )
    if "retention_days" not in existing:
        op.add_column(table, sa.Column("retention_days", sa.Integer(), nullable=True))
    if "deleted_by" not in existing:
        op.add_column(table, sa.Column("deleted_by", sa.String(128), nullable=True))
        op.create_foreign_key(
            f"fk_{table}_deleted_by_users",
            table,
            "users",
            ["deleted_by"],
            ["id"],
            ondelete="SET NULL",
        )
    index_name = f"ix_{table}_tenant_deleted"
    if index_name not in _indexes(table):
        op.create_index(index_name, table, ["institution_id", "deleted_at"])


def upgrade() -> None:
    _add_lifecycle_columns("exam_templates")
    _add_lifecycle_columns("exam_papers")


def downgrade() -> None:
    for table in ("exam_templates", "exam_papers"):
        index_name = f"ix_{table}_tenant_deleted"
        if index_name in _indexes(table):
            op.drop_index(index_name, table_name=table)
        existing = _columns(table)
        if "deleted_by" in existing:
            op.drop_constraint(f"fk_{table}_deleted_by_users", table, type_="foreignkey")
            op.drop_column(table, "deleted_by")
        for column in ("retention_days", "purge_after", "deleted_at"):
            if column in existing:
                op.drop_column(table, column)
