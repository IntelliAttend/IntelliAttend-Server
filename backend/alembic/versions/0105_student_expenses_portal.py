"""Student Expenses Portal: student_expenses_admin persona + wider users.role.

Revision ID: qa0105_student_expenses_portal
Revises: qa0104_student_expenses
Create Date: 2026-12-11

Adds the `student_expenses_admin` persona to the assignment check constraint
and widens `users.role` so the portal role fits. No new tables; portal users
are ordinary tenant users provisioned through Firebase Admin by Super Admin.
"""

import sqlalchemy as sa

from alembic import op

revision = "qa0105_student_expenses_portal"
down_revision = "qa0104_student_expenses"
branch_labels = None
depends_on = None

_BASE_PERSONAS = (
    "'principal', 'admin', 'hod', 'faculty', 'student', 'registrar', "
    "'accounts', 'exam_cell', 'watchman', 'store_keeper', 'warden', "
    "'accounts_admin', 'accounts_accountant', 'accounts_manager', "
    "'accounts_auditor', 'accounts_read_only', 'hostel_admin', "
    "'kitchen_manager', 'viewer'"
)
OLD_PERSONAS = _BASE_PERSONAS
NEW_PERSONAS = _BASE_PERSONAS + ", 'student_expenses_admin'"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE user_role_assignments DROP CONSTRAINT IF EXISTS ck_user_role_assignments_persona"
    )
    op.create_check_constraint(
        "ck_user_role_assignments_persona",
        "user_role_assignments",
        f"persona IN ({NEW_PERSONAS})",
    )
    op.alter_column("users", "role", existing_type=sa.String(20), type_=sa.String(40), existing_nullable=False)


def downgrade() -> None:
    op.execute(
        "DELETE FROM user_role_assignments WHERE persona = 'student_expenses_admin'"
    )
    op.execute(
        "ALTER TABLE user_role_assignments DROP CONSTRAINT IF EXISTS ck_user_role_assignments_persona"
    )
    op.create_check_constraint(
        "ck_user_role_assignments_persona",
        "user_role_assignments",
        f"persona IN ({OLD_PERSONAS})",
    )
    op.alter_column("users", "role", existing_type=sa.String(40), type_=sa.String(20), existing_nullable=False)
