"""Phase 6: strict two-plane separation — no platform roles in tenant institution_roles."""

from __future__ import annotations

from sqlalchemy import text

from alembic import op

revision = "qa0130_plane_separation_no_platform_roles_in_tenant"
down_revision = "qa0129_phase6_hardening_admin_name_and_rls"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Clean child references first.
    op.execute(text("""
        DELETE FROM role_capability_overrides
        WHERE role_key = 'super_admin';
    """))
    op.execute(text("""
        DELETE FROM institution_role_permissions
        WHERE role_key = 'super_admin';
    """))
    op.execute(text("""
        DELETE FROM user_roles
        WHERE role_key = 'super_admin';
    """))
    op.execute(text("""
        DELETE FROM institution_roles
        WHERE role_key = 'super_admin' OR scope_class = 'platform';
    """))
    op.execute(text("""
        ALTER TABLE institution_roles
        ADD CONSTRAINT ck_institution_roles_no_platform_roles
        CHECK (role_key <> 'super_admin' AND scope_class <> 'platform');
    """))


def downgrade() -> None:
    op.execute(text("""
        ALTER TABLE institution_roles
        DROP CONSTRAINT IF EXISTS ck_institution_roles_no_platform_roles;
    """))
