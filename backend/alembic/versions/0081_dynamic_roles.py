"""institution admin rename and super-admin-defined role metadata

Revision ID: 0081_dynamic_roles
Revises: 0080_tenant_audit
Create Date: 2026-11-26

`infrastructure_admin` was a campus engineer role. The institution-facing name
is `institution_admin` — the person who operates inside the campus. Roles also
gain a UI axis and a `use_static_floor` flag so the super admin can define a
role's permissions precisely instead of inheriting the hardcoded role map.
"""

from alembic import op
import sqlalchemy as sa

revision = "0081_dynamic_roles"
down_revision = "0080_tenant_audit"
branch_labels = None
depends_on = None

ROLE_VALUES = (
    "student", "faculty", "admin", "super_admin", "hod", "principal",
    "board", "watchman", "institution_admin",
)


def _rename(bind) -> None:
    """Migrate every stored occurrence of the old role value."""
    bind.execute(
        sa.text(
            "UPDATE users SET role='institution_admin' WHERE role='infrastructure_admin'"
        )
    )
    for table in ("institution_roles", "institution_role_permissions", "user_roles"):
        bind.execute(
            sa.text(
                f"UPDATE {table} SET role_key='institution_admin' "
                f"WHERE role_key='infrastructure_admin'"
            )
        )
    bind.execute(
        sa.text(
            "UPDATE institution_roles SET name='Institution Admin' "
            "WHERE role_key='institution_admin'"
        )
    )


def upgrade() -> None:
    bind = op.get_bind()
    _rename(bind)

    bind.execute(sa.text("ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_users_role"))
    values = ", ".join(f"'{v}'::character varying" for v in ROLE_VALUES)
    bind.execute(
        sa.text(
            f"ALTER TABLE users ADD CONSTRAINT ck_users_role "
            f"CHECK (role = ANY (ARRAY[{values}]))"
        )
    )

    op.add_column("institution_roles", sa.Column("axis", sa.String(40), nullable=True))
    op.add_column(
        "institution_roles",
        sa.Column("use_static_floor", sa.Boolean(), nullable=False, server_default=sa.true()),
    )


def downgrade() -> None:
    bind = op.get_bind()
    op.drop_column("institution_roles", "use_static_floor")
    op.drop_column("institution_roles", "axis")

    bind.execute(
        sa.text(
            "UPDATE users SET role='infrastructure_admin' WHERE role='institution_admin'"
        )
    )
    for table in ("institution_roles", "institution_role_permissions", "user_roles"):
        bind.execute(
            sa.text(
                f"UPDATE {table} SET role_key='infrastructure_admin' "
                f"WHERE role_key='institution_admin'"
            )
        )
    bind.execute(sa.text("ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_users_role"))
    values = ", ".join(
        f"'{v}'::character varying"
        for v in (
            "student", "faculty", "admin", "super_admin", "hod", "principal",
            "board", "watchman", "infrastructure_admin",
        )
    )
    bind.execute(
        sa.text(
            f"ALTER TABLE users ADD CONSTRAINT ck_users_role "
            f"CHECK (role = ANY (ARRAY[{values}]))"
        )
    )
