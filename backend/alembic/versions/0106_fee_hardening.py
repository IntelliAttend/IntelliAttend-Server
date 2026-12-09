"""Fee hardening: receipt number uniqueness guard and institution_id checks.

Revision ID: 0106_fee_hardening
Revises: 0105_admission_office_docs_photo
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0106_fee_hardening"
down_revision: str | None = "0105_admission_office_docs_photo"
branch_labels = None
depends_on = None


def _has_nulls(bind, table: str) -> bool:
    res = bind.execute(sa.text(f"SELECT 1 FROM {table} WHERE institution_id IS NULL LIMIT 1")).first()
    return res is not None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())

    # Receipt number uniqueness per institution (guarded; skip if dupes exist).
    if "fee_receipts" in tables:
        dup = bind.execute(sa.text(
            """
            SELECT institution_id, number, COUNT(*) c
            FROM fee_receipts
            WHERE number IS NOT NULL
            GROUP BY institution_id, number
            HAVING COUNT(*) > 1
            LIMIT 1
            """
        )).first()
        existing = {u["name"] for u in insp.get_unique_constraints("fee_receipts")}
        if dup is None and "uq_fee_receipts_institution_number" not in existing:
            # Postgres can create unique index concurrently in autocommit; keep simple here.
            op.create_unique_constraint(
                "uq_fee_receipts_institution_number",
                "fee_receipts",
                ["institution_id", "number"],
            )

    # Institution_id NOT NULL hardening: only enforce when no null rows exist.
    for table in [
        "fee_firms",
        "fee_heads",
        "fee_structures",
        "fee_structure_lines",
        "fee_agreements",
        "fee_agreement_lines",
        "fee_receipts",
        "fee_adjustments",
        "fee_refunds",
    ]:
        if table not in tables:
            continue
        if _has_nulls(bind, table):
            # Leave nullable; operator must backfill before tightening.
            continue
        with op.batch_alter_table(table) as batch:
            batch.alter_column("institution_id", existing_type=sa.String(length=20), nullable=False)


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())
    if "fee_receipts" in tables:
        existing = {u["name"] for u in insp.get_unique_constraints("fee_receipts")}
        if "uq_fee_receipts_institution_number" in existing:
            op.drop_constraint("uq_fee_receipts_institution_number", "fee_receipts", type_="unique")
    for table in [
        "fee_firms",
        "fee_heads",
        "fee_structures",
        "fee_structure_lines",
        "fee_agreements",
        "fee_agreement_lines",
        "fee_receipts",
        "fee_adjustments",
        "fee_refunds",
    ]:
        if table not in tables:
            continue
        with op.batch_alter_table(table) as batch:
            batch.alter_column("institution_id", existing_type=sa.String(length=20), nullable=True)
