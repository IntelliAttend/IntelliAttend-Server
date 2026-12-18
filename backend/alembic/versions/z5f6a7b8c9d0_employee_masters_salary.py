"""employee masters CRUD + salary/statutory foundation (phases 5-7 support)

Revision ID: z5f6a7b8c9d0
Revises: y4e5f6a7b8c9
Create Date: 2026-12-17

New tables only; no changes to existing employee columns. Statutory
rates/ceilings are institution-entered data (never seeded defaults).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "z5f6a7b8c9d0"
down_revision = "y4e5f6a7b8c9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "employee_master_options",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("value", sa.String(100), nullable=False),
        sa.Column("sort_order", sa.Integer, nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.String(128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("institution_id", "kind", "value", name="uq_employee_master_options_institution_kind_value"),
    )
    op.create_index("ix_employee_master_options_institution_id", "employee_master_options", ["institution_id"])
    op.create_index("ix_employee_master_options_kind", "employee_master_options", ["kind"])

    op.create_table(
        "employee_salary_structures",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("employee_id", sa.String(40), sa.ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("effective_from", sa.Date, nullable=False),
        sa.Column("currency", sa.String(10), nullable=False, server_default="INR"),
        sa.Column("components", sa.JSON, nullable=False),
        sa.Column("notes", sa.Text, nullable=True),
        sa.Column("created_by", sa.String(128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("employee_id", "effective_from", name="uq_employee_salary_structures_employee_effective"),
    )
    op.create_index("ix_employee_salary_structures_institution_id", "employee_salary_structures", ["institution_id"])
    op.create_index("ix_employee_salary_structures_employee_id", "employee_salary_structures", ["employee_id"])

    op.create_table(
        "employee_statutory_configs",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("effective_from", sa.Date, nullable=False),
        sa.Column("pf_rate_percent", sa.Numeric(6, 3), nullable=True),
        sa.Column("pf_wage_ceiling", sa.Numeric(14, 2), nullable=True),
        sa.Column("pf_basis", sa.String(20), nullable=False, server_default="basic"),
        sa.Column("esi_wage_ceiling", sa.Numeric(14, 2), nullable=True),
        sa.Column("esi_employee_rate_percent", sa.Numeric(6, 3), nullable=True),
        sa.Column("esi_employer_rate_percent", sa.Numeric(6, 3), nullable=True),
        sa.Column("created_by", sa.String(128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("institution_id", "effective_from", name="uq_employee_statutory_configs_institution_effective"),
    )
    op.create_index("ix_employee_statutory_configs_institution_id", "employee_statutory_configs", ["institution_id"])


def downgrade() -> None:
    op.drop_table("employee_statutory_configs")
    op.drop_table("employee_salary_structures")
    op.drop_table("employee_master_options")
