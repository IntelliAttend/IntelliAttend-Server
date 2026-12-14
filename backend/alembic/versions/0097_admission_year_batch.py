"""Admission knows its year and intake cohort (B1/B5).

Revision ID: 0097_admission_year_batch
Revises: 0096_fee_year

An enquiry already knows which academic year it belongs to and which batch
it will join. Both were previously lost - the record kept only a bare
batch_year integer, so the cohort could not be answered years later.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0097_admission_year_batch"
down_revision: str | None = "0096_fee_year"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _insp() -> sa.Inspector:
    return sa.inspect(op.get_bind())


def upgrade() -> None:
    cols = {c["name"] for c in _insp().get_columns("admissions")}
    if "academic_year" not in cols:
        op.add_column("admissions", sa.Column("academic_year", sa.String(7), nullable=True))
        op.create_index("ix_admissions_academic_year", "admissions", ["academic_year"])
    if "batch_id" not in cols:
        op.add_column("admissions", sa.Column("batch_id", sa.Integer(), nullable=True))
        op.create_index("ix_admissions_batch_id", "admissions", ["batch_id"])
        op.create_foreign_key(
            "fk_admissions_batch", "admissions", "admission_batches",
            ["batch_id"], ["id"], ondelete="SET NULL",
        )

    # Backfill the year from the linked section where one exists; otherwise
    # leave NULL. A guessed year is worse than an honest gap.
    op.get_bind().execute(
        sa.text(
            "UPDATE admissions SET academic_year = s.academic_year "
            "FROM sections s WHERE admissions.section_id = s.id "
            "AND admissions.academic_year IS NULL"
        )
    )


def downgrade() -> None:
    op.drop_constraint("fk_admissions_batch", "admissions", type_="foreignkey")
    op.drop_index("ix_admissions_batch_id", table_name="admissions")
    op.drop_index("ix_admissions_academic_year", table_name="admissions")
    op.drop_column("admissions", "batch_id")
    op.drop_column("admissions", "academic_year")