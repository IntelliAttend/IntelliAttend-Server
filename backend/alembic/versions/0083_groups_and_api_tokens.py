"""user groups and scoped API tokens

Revision ID: 0083_groups_and_api_tokens
Revises: 0082_role_capability_switches
Create Date: 2026-11-26
"""

import sqlalchemy as sa

from alembic import op

revision = "0083_groups_and_api_tokens"
down_revision = "0082_role_capability_switches"
branch_labels = None
depends_on = None

TABLES = (
    "institution_user_groups",
    "institution_user_group_members",
    "institution_user_group_roles",
    "tenant_api_tokens",
)


def upgrade() -> None:
    op.create_table(
        "institution_user_groups",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("group_key", sa.String(40), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.String(500), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.String(128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("institution_id", "group_key", name="uq_group_institution_key"),
    )
    op.create_table(
        "institution_user_group_members",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("group_id", sa.String(40), sa.ForeignKey("institution_user_groups.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(128), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("added_by", sa.String(128), nullable=True),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("group_id", "user_id", name="uq_group_member"),
    )
    op.create_table(
        "institution_user_group_roles",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("group_id", sa.String(40), sa.ForeignKey("institution_user_groups.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role_key", sa.String(40), nullable=False),
        sa.Column("scope_type", sa.String(20), nullable=True),
        sa.Column("scope_id", sa.String(64), nullable=True),
        sa.Column("granted_by", sa.String(128), nullable=True),
        sa.Column("granted_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("group_id", "role_key", "scope_type", "scope_id", name="uq_group_role"),
    )
    op.create_table(
        "tenant_api_tokens",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("token_prefix", sa.String(24), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("role_keys", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("scope_type", sa.String(20), nullable=True),
        sa.Column("scope_id", sa.String(64), nullable=True),
        sa.Column("created_by", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )
    for table in TABLES:
        op.create_index(f"ix_{table}_institution", table, ["institution_id"])
    op.create_index("ix_group_members_user", "institution_user_group_members", ["institution_id", "user_id"])

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for table in TABLES:
            bind.execute(
                sa.text(
                    f"CREATE POLICY tenant_isolation ON {table} FOR ALL USING ("
                    "current_setting('app.current_platform', true) = 'true' "
                    "OR institution_id = current_setting('app.current_institution_id', true))"
                )
            )
            bind.execute(sa.text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
            bind.execute(sa.text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
