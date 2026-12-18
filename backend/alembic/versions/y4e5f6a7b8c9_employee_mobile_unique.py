"""unique employee mobile per institution

Revision ID: y4e5f6a7b8c9
Revises: x3c4d5e6f7a8b9
Create Date: 2026-12-17

One employee (one mobile) per institution. This migration fails loudly on
existing duplicates rather than deleting data — resolve duplicates manually
before applying to any production database.
"""

from __future__ import annotations

from alembic import op

revision = "y4e5f6a7b8c9"
down_revision = "x3c4d5e6f7a8b9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    duplicates = conn.exec_driver_sql(
        "SELECT institution_id, mobile_number, count(*) FROM employees "
        "GROUP BY institution_id, mobile_number HAVING count(*) > 1"
    ).fetchall()
    if duplicates:
        raise RuntimeError(
            f"Cannot add unique employee mobile: {len(duplicates)} duplicate "
            "institution/mobile pairs exist. Resolve them before migrating."
        )
    op.create_unique_constraint(
        "uq_employees_institution_mobile", "employees", ["institution_id", "mobile_number"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_employees_institution_mobile", "employees", type_="unique")
