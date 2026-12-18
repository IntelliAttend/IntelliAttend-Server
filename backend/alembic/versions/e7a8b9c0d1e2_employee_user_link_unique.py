"""one login user linked to at most one employee (partial unique index)

Revision ID: e7a8b9c0d1e2
Revises: e6a7b8c9d0e1
Create Date: 2026-12-17

employees.user_id is optional (employees may exist without logins). Where a
login IS linked, it must belong to exactly one employee record. A partial
unique index enforces this at the DB level on top of the service pre-check.
"""

from __future__ import annotations

from alembic import op

revision = "e7a8b9c0d1e2"
down_revision = "e6a7b8c9d0e1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE UNIQUE INDEX uq_employees_user_id_linked "
        "ON employees (user_id) WHERE user_id IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_employees_user_id_linked")
