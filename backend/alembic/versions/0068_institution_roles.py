"""roles as institution data

The platform owned a hardcoded map from role name to permissions, so
"who controls what" could not differ between two campuses: a school that
wanted a dean, a registrar and an accounts officer had nowhere to say so.

These four tables make it sayable:

  institution_roles             what a role is, and how far it reaches
  institution_role_permissions  what it may do
  user_roles                    who holds it, over what scope
  user_capability_overrides     the exception, for one person

The seed materialises the platform's own roles for every institution, so
behaviour is unchanged on the day this lands: the same people hold the
same permissions, and the resolver falls back to the hardcoded map for any
institution that has not adopted its own role configuration.

Revision ID: 0068_institution_roles
Revises: 0067_grant_lifecycle_modules
Create Date: 2026-11-15
"""

import sqlalchemy as sa

from alembic import op

revision = "0068_institution_roles"
down_revision = "0067_grant_lifecycle_modules"
branch_labels = None
depends_on = None

_ROLES = "institution_roles"
_ROLE_PERMISSIONS = "institution_role_permissions"
_USER_ROLES = "user_roles"
_USER_OVERRIDES = "user_capability_overrides"


def upgrade() -> None:
    op.create_table(
        _ROLES,
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("role_key", sa.String(40), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("scope_class", sa.String(20), nullable=False, server_default="institution"),
        sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("rank", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_by", sa.String(128), nullable=True),
        sa.Column("updated_by", sa.String(128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("institution_id", "role_key"),
    )
    op.create_index("ix_institution_roles_institution", _ROLES, ["institution_id"])
    op.create_index("ix_institution_roles_key", _ROLES, ["institution_id", "role_key"])
    op.create_check_constraint(
        "ck_institution_roles_scope_class",
        _ROLES,
        "scope_class IN ('self','class','department','program','campus','institution','platform')",
    )

    op.create_table(
        _ROLE_PERMISSIONS,
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("role_key", sa.String(40), nullable=False),
        sa.Column("permission", sa.String(60), nullable=False),
        sa.Column("allowed", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("updated_by", sa.String(128), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("institution_id", "role_key", "permission"),
    )
    op.create_index(
        "ix_institution_role_permissions_role",
        _ROLE_PERMISSIONS,
        ["institution_id", "role_key"],
    )

    op.create_table(
        _USER_ROLES,
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("user_id", sa.String(128), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("role_key", sa.String(40), nullable=False),
        sa.Column("scope_type", sa.String(20), nullable=True),
        sa.Column("scope_id", sa.String(64), nullable=True),
        sa.Column("granted_by", sa.String(128), nullable=True),
        sa.Column(
            "granted_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_user_roles_user", _USER_ROLES, ["user_id"])
    op.create_index(
        "ix_user_roles_institution", _USER_ROLES, ["institution_id", "role_key"]
    )
    op.create_index("ix_user_roles_lookup", _USER_ROLES, ["institution_id", "user_id"])
    op.create_check_constraint(
        "ck_user_roles_scope_type",
        _USER_ROLES,
        "scope_type IS NULL OR scope_type IN ('department','section','program','campus')",
    )

    op.create_table(
        _USER_OVERRIDES,
        sa.Column("user_id", sa.String(128), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("permission", sa.String(60), nullable=False),
        sa.Column("allowed", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("updated_by", sa.String(128), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("user_id", "institution_id", "permission"),
    )
    op.create_index(
        "ix_user_capability_overrides_institution", _USER_OVERRIDES, ["institution_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_user_capability_overrides_institution", table_name=_USER_OVERRIDES)
    op.drop_table(_USER_OVERRIDES)
    op.drop_index("ix_user_roles_lookup", table_name=_USER_ROLES)
    op.drop_index("ix_user_roles_institution", table_name=_USER_ROLES)
    op.drop_index("ix_user_roles_user", table_name=_USER_ROLES)
    op.drop_table(_USER_ROLES)
    op.drop_index("ix_institution_role_permissions_role", table_name=_ROLE_PERMISSIONS)
    op.drop_table(_ROLE_PERMISSIONS)
    op.drop_index("ix_institution_roles_key", table_name=_ROLES)
    op.drop_index("ix_institution_roles_institution", table_name=_ROLES)
    op.drop_table(_ROLES)
