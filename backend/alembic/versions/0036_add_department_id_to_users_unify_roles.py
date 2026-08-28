"""0036_add_department_id_to_users_unify_roles

Adds department_id FK to users table for RBAC scoping.
Updates the role CHECK constraint to include all 9 system roles.
Adds composite indexes for role-based queries.

Revision ID: 0036
Revises: 0035_widen_period_alert_types
Create Date: 2026-08-28
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0036"
down_revision: Union[str, Sequence[str], None] = "0035_widen_period_alert_types"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Add department_id column (nullable, SET NULL on department delete)
    op.add_column(
        "users",
        sa.Column(
            "department_id",
            sa.String(20),
            sa.ForeignKey("departments.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )

    # 2. Update CHECK constraint to include all 9 roles
    op.execute("ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_users_role")
    op.execute(
        "ALTER TABLE users ADD CONSTRAINT ck_users_role CHECK ("
        "role IN ('student', 'faculty', 'admin', 'super_admin', 'hod', 'principal', "
        "'board', 'watchman', 'infrastructure_admin')"
        ")"
    )

    # 3. Add composite indexes for RBAC query patterns
    op.create_index("ix_users_institution_role", "users", ["institution_id", "role"])
    op.create_index("ix_users_department_role", "users", ["department_id", "role"])


def downgrade() -> None:
    op.drop_index("ix_users_department_role", table_name="users")
    op.drop_index("ix_users_institution_role", table_name="users")

    op.execute("ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_users_role")
    op.execute(
        "ALTER TABLE users ADD CONSTRAINT ck_users_role CHECK ("
        "role IN ('student', 'faculty', 'admin', 'super_admin', 'hod', 'principal', 'board')"
        ")"
    )

    op.drop_column("users", "department_id")
