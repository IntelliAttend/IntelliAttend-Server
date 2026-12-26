"""Allow Accounts personas in contextual role assignments.

Revision ID: qa0095_accounts_personas
Revises: qa0094_accounts_management
Create Date: 2026-12-04

The Accounts module added five personas to the capability matrix, but the
persisted persona check constraint still only accepted the legacy set, so an
accounts_admin/accountant/manager/auditor/read_only assignment could not be
saved. This widens the constraint to the same set as capabilities.PERSONAS.
"""

import sqlalchemy as sa

from alembic import op

revision = "qa0095_accounts_personas"
down_revision = "qa0094_accounts_management"
branch_labels = None
depends_on = None

CONSTRAINT = "ck_user_role_assignments_persona"
TABLE = "user_role_assignments"

LEGACY = (
    "principal", "admin", "hod", "faculty", "student", "registrar",
    "accounts", "exam_cell", "watchman", "kitchen_manager", "hostel_admin",
    "store_keeper", "accountant", "viewer", "warden",
)
ACCOUNTS = (
    "accounts_admin", "accounts_accountant", "accounts_manager",
    "accounts_auditor", "accounts_read_only",
)


def _expression(values) -> str:
    return "persona IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def _replace(values) -> None:
    # Raw SQL: the ORM naming convention would double-prefix a ck_ name when
    # passed to op.drop_constraint (see migration 0057).
    op.execute(sa.text(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {CONSTRAINT}"))
    op.execute(
        sa.text(f"ALTER TABLE {TABLE} ADD CONSTRAINT {CONSTRAINT} CHECK ({_expression(values)})")
    )


def upgrade() -> None:
    _replace(LEGACY + ACCOUNTS)


def downgrade() -> None:
    _replace(LEGACY)
