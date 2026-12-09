"""Year-scoped money lines (C1/C2/C8).

Revision ID: 0096_fee_year
Revises: 0095_academic_year_normalization

A fee agreement is per academic year, so the receipts and adjustments that
settle it must carry the same year. Without this, an unallocated receipt or
a waiver could not be attributed to a session, and the ledger would either
combine years or drop the line. Adds campus_id to receipts (C6) at the same
time, because it was used for numbering but never stored.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0096_fee_year"
down_revision: str | None = "0095_academic_year_normalization"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _insp() -> sa.Inspector:
    return sa.inspect(op.get_bind())


def upgrade() -> None:
    bind = op.get_bind()
    for table in ("fee_receipts", "fee_adjustments"):
        cols = {c["name"] for c in _insp().get_columns(table)}
        if "academic_year" not in cols:
            op.add_column(table, sa.Column("academic_year", sa.String(7), nullable=True))
            op.create_index(f"ix_{table}_academic_year", table, ["academic_year"])

    receipt_cols = {c["name"] for c in _insp().get_columns("fee_receipts")}
    if "campus_id" not in receipt_cols:
        op.add_column("fee_receipts", sa.Column("campus_id", sa.String(50), nullable=True))
        op.create_index("ix_fee_receipts_campus_id", "fee_receipts", ["campus_id"])
        op.create_foreign_key(
            "fk_fee_receipts_campus",
            "fee_receipts", "campuses",
            ["institution_id", "campus_id"], ["institution_id", "id"],
            ondelete="RESTRICT",
        )

    # Backfill from the linked agreement where one exists. Unallocated lines
    # stay NULL and are reported by the audit rather than guessed.
    for table in ("fee_receipts", "fee_adjustments"):
        bind.execute(
            sa.text(
                f"UPDATE {table} SET academic_year = a.academic_year "
                f"FROM fee_agreements a WHERE {table}.agreement_id = a.id "
                f"AND {table}.academic_year IS NULL"
            )
        )

    # Uniqueness: one active agreement per student per year (C3).
    bind.execute(
        sa.text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_fee_agreements_student_year_active "
            "ON fee_agreements (institution_id, student_id, academic_year) "
            "WHERE status = 'active'"
        )
    )
    bind.execute(
        sa.text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_fee_structures_tenant_code_year_program "
            "ON fee_structures (institution_id, code, academic_year, programme_id) "
            "WHERE is_active = true"
        )
    )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("DROP INDEX IF EXISTS uq_fee_structures_tenant_code_year_program"))
    bind.execute(sa.text("DROP INDEX IF EXISTS uq_fee_agreements_student_year_active"))
    op.drop_constraint("fk_fee_receipts_campus", "fee_receipts", type_="foreignkey")
    for table in ("fee_receipts", "fee_adjustments"):
        op.drop_index(f"ix_{table}_academic_year", table_name=table)
        op.drop_column(table, "academic_year")
