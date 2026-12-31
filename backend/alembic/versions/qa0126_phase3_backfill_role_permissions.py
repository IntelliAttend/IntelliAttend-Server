"""Phase 3: Backfill institution_role_permissions for existing system roles."""

from __future__ import annotations

from sqlalchemy import text

from alembic import op

revision = "qa0126_phase3_backfill_role_permissions"
down_revision = "qa0125_phase1a_role_access"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Build per-role permission inserts from the platform's system role
    # catalogue so each institution gets exactly the baseline its roles
    # imply (no over-granting, no overwriting admin customizations).
    from app.core.rbac.system_roles import SYSTEM_ROLES

    rows = []
    for role in SYSTEM_ROLES:
        for perm in role.permissions:
            rows.append((role.key, perm.value))

    # Insert in chunks via a single multi-values statement per role to stay
    # set-based and idempotent.
    for role_key, _ in { (r[0]) : None for r in rows }.items():
        perms = sorted({p for (rk, p) in rows if rk == role_key})
        if not perms:
            continue
        values = ", ".join(f"('{p}')" for p in perms)
        op.execute(text(f"""
            INSERT INTO institution_role_permissions (institution_id, role_key, permission, allowed)
            SELECT ir.institution_id, '{role_key}', v.permission, TRUE
            FROM institution_roles ir
            CROSS JOIN (VALUES {values}) AS v(permission)
            WHERE ir.is_system = TRUE AND ir.role_key = '{role_key}'
            ON CONFLICT (institution_id, role_key, permission) DO NOTHING;
        """))


def downgrade() -> None:
    pass
