"""Section metadata for attempt policies, mark formulas and page limits.

Revision ID: 0097_exam_section_metadata
Revises: 0096_exam_lifecycle

Adds ``exam_paper_sections.metadata_json``: a small, optional JSON document
that carries section-level rules which cannot be derived from ``title`` or
``instructions`` — most importantly "answer any N of M" attempt policies and
mark formulas such as ``5x4=20``.

The column is additive and nullable-free with an empty-object default, so
existing papers read ``{}`` and behave exactly as before. Nothing is
backfilled and no existing value is rewritten. The question-type CHECK
constraint is untouched: the detailed question kind lives inside
``content_json._ia.kind`` instead.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0097_exam_section_metadata"
down_revision: str | None = "0096_exam_lifecycle"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if "metadata_json" in _columns("exam_paper_sections"):
        return
    op.add_column(
        "exam_paper_sections",
        sa.Column(
            "metadata_json",
            sa.JSON().with_variant(
                postgresql.JSONB(astext_type=sa.Text()), "postgresql"
            ),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
    )


def downgrade() -> None:
    if "metadata_json" not in _columns("exam_paper_sections"):
        return
    op.drop_column("exam_paper_sections", "metadata_json")
