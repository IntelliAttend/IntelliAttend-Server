"""Phase 6 hardening: admin display name alignment."""

from __future__ import annotations

from sqlalchemy import text

from alembic import op

revision = "qa0129_phase6_hardening_admin_name_and_rls"
down_revision = "qa0128_phase5_invitations_and_first_login"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(text("""
        UPDATE institution_roles
        SET name = 'Institution Admin'
        WHERE role_key = 'admin' AND name = 'Administrator';
    """))


def downgrade() -> None:
    op.execute(text("""
        UPDATE institution_roles
        SET name = 'Administrator'
        WHERE role_key = 'admin' AND name = 'Institution Admin';
    """))
