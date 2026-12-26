"""Backfill users.institution_id from tenant-owned profile rows.

Student and faculty provisioning created the ``users`` row without setting
``institution_id``. The ORM profile rows were stamped correctly, but every
tenant-scoped read of the user (``guard_fetch_or_none``, ``scope_select``)
then returned None: enrollments failed with STUDENT_NOT_FOUND and the
admission -> identity-card auto-issue was skipped because the user had no
tenant to resolve a card template from.

The provisioning code is fixed separately; this migration repairs rows that
were already created before the fix shipped. It is intentionally a data-only
migration: no schema change, no rebase, and a no-op downgrade (once the column
is populated we cannot distinguish those rows from genuinely global users).

Revision ID: 0101_backfill_user_tenant
Revises: 0100_standard_register_header
Note: the revision id is kept under 32 characters for alembic_version.
"""

from alembic import op

revision = "0101_backfill_user_tenant"
down_revision = "0100_standard_register_header"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # FORCE RLS applies to the table owner as well. Use the documented
    # platform bypass for this one repair transaction.
    op.execute("SET LOCAL app.current_platform = 'true'")
    op.execute(
        """
        UPDATE users u
           SET institution_id = p.institution_id
          FROM student_profiles p
         WHERE p.user_id = u.id
           AND u.institution_id IS NULL
           AND p.institution_id IS NOT NULL
        """
    )
    op.execute(
        """
        UPDATE users u
           SET institution_id = p.institution_id
          FROM faculty_profiles p
         WHERE p.user_id = u.id
           AND u.institution_id IS NULL
           AND p.institution_id IS NOT NULL
        """
    )


def downgrade() -> None:
    # Irreversible by design: see module docstring.
    return None
