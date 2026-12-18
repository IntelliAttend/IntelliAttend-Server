"""employee foundation corrections (architecture audit)

Revision ID: w2b3c4d5e6f7
Revises: u1a2b3c4d5e6
Create Date: 2026-12-16

Corrections from the foundation audit:
- employees.institution_id NOT NULL (tenant ownership is mandatory).
- Composite FK employees(institution_id, department_id) ->
  departments(institution_id, id) ON DELETE SET NULL (department_id):
  an employee can no longer reference another institution's department
  even by direct SQL. Requires UNIQUE(institution_id, id) on departments.
- FK employees.reporting_manager_user_id -> users.id ON DELETE SET NULL
  (previously unconstrained free text).
- Tenant-leading indexes for onboarding/active/created list paths.
"""

from __future__ import annotations

from alembic import op

revision = "w2b3c4d5e6f7"
down_revision = "u1a2b3c4d5e6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("employees", "institution_id", nullable=False)
    op.create_unique_constraint(
        "uq_departments_institution_id_id", "departments", ["institution_id", "id"]
    )
    op.drop_constraint("fk_employees_department_id_departments", "employees", type_="foreignkey")
    op.create_foreign_key(
        "fk_employees_department_tenant",
        "employees",
        "departments",
        ["institution_id", "department_id"],
        ["institution_id", "id"],
        ondelete="SET NULL (department_id)",
    )
    op.create_foreign_key(
        "fk_employees_reporting_manager_users",
        "employees",
        "users",
        ["reporting_manager_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_employees_institution_onboarding",
        "employees",
        ["institution_id", "onboarding_status"],
    )
    op.create_index(
        "ix_employees_institution_active",
        "employees",
        ["institution_id", "is_active"],
    )
    op.create_index(
        "ix_employees_institution_created",
        "employees",
        ["institution_id", "created_at"],
    )
    op.create_index(
        "ix_employee_events_employee_created",
        "employee_employment_events",
        ["employee_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_employee_events_employee_created", table_name="employee_employment_events")
    op.drop_index("ix_employees_institution_created", table_name="employees")
    op.drop_index("ix_employees_institution_active", table_name="employees")
    op.drop_index("ix_employees_institution_onboarding", table_name="employees")
    op.drop_constraint("fk_employees_reporting_manager_users", "employees", type_="foreignkey")
    op.drop_constraint("fk_employees_department_tenant", "employees", type_="foreignkey")
    op.create_foreign_key(
        "fk_employees_department_id_departments",
        "employees",
        "departments",
        ["department_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.drop_constraint("uq_departments_institution_id_id", "departments", type_="unique")
    op.alter_column("employees", "institution_id", nullable=True)
