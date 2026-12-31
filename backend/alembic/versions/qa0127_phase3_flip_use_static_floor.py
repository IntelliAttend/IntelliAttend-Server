"""Phase 3: Flip use_static_floor to FALSE for tenant system roles (except super_admin)."""

from __future__ import annotations

from sqlalchemy import text

from alembic import op

revision = "qa0127_phase3_flip_use_static_floor"
down_revision = "qa0126_phase3_backfill_role_permissions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(text("""
        UPDATE institution_roles
        SET use_static_floor = FALSE
        WHERE is_system = TRUE AND role_key != 'super_admin';
    """))


def downgrade() -> None:
    op.execute(text("""
        UPDATE institution_roles
        SET use_static_floor = TRUE
        WHERE is_system = TRUE AND role_key IN
            ('admin','principal','hod','faculty','institution_admin','watchman','board','student');
    """))
