"""salary structure redesign: fixed deductions + employer PF rate

Revision ID: e6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-12-17

Adds employee_salary_structures.deductions (fixed monthly deductions entered
by payroll, e.g. professional tax / fixed TDS — statutory PF/ESI are computed
from config, never entered) and employee_statutory_configs.pf_employer_rate_percent
(null = fall back to the employee PF rate when estimating employer PF).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "e6a7b8c9d0e1"
down_revision = "e5f6a7b8c9d0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "employee_salary_structures",
        sa.Column("deductions", sa.JSON, nullable=False, server_default="{}"),
    )
    op.add_column(
        "employee_statutory_configs",
        sa.Column("pf_employer_rate_percent", sa.Numeric(6, 3), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("employee_statutory_configs", "pf_employer_rate_percent")
    op.drop_column("employee_salary_structures", "deductions")
