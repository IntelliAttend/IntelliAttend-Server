"""Extend ck_users_role with office/portal roles incl. student_expenses_admin.

Revision ID: qa0106_users_role_portal
Revises: qa0105_student_expenses_portal
Create Date: 2026-12-11
"""

from alembic import op

revision = "qa0106_users_role_portal"
down_revision = "qa0105_student_expenses_portal"
branch_labels = None
depends_on = None

ROLES = (
    "'student', 'faculty', 'admin', 'super_admin', 'hod', 'principal', "
    "'board', 'watchman', 'institution_admin', 'warden', 'hostel_admin', "
    "'kitchen_manager', 'store_keeper', 'accountant', 'viewer', 'registrar', "
    "'accounts', 'exam_cell', 'dean', 'accounts_admin', 'accounts_accountant', "
    "'accounts_manager', 'accounts_auditor', 'accounts_read_only', "
    "'student_expenses_admin'"
)
BASE_ROLES = (
    "'student', 'faculty', 'admin', 'super_admin', 'hod', 'principal', "
    "'board', 'watchman', 'institution_admin'"
)


def upgrade() -> None:
    op.execute("ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_users_role")
    op.create_check_constraint("ck_users_role", "users", f"role IN ({ROLES})")


def downgrade() -> None:
    op.execute(
        "ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_users_role"
    )
    op.create_check_constraint("ck_users_role", "users", f"role IN ({BASE_ROLES})")
