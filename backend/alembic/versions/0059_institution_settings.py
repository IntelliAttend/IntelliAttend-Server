"""institution settings - typed, scoped, validated tenant configuration

The store behind CONTEXT.md rule 6: "No free-form settings. Every key has a
schema, a default and a validator."

One row per (institution, scope_type, scope_id, key). The registry in
app/core/settings.py decides which keys exist, what type they hold, what the
default is and how a value is validated - so an unregistered key cannot be
stored and a bad value is refused rather than silently repaired.

Scope chain: section -> program -> department -> campus -> institution.

Revision ID: 0059_institution_settings
Revises: 0058_fees
Create Date: 2026-11-11
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0059_institution_settings"
down_revision = "0058_fees"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "institution_settings",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("scope_type", sa.String(20), nullable=False, server_default="institution"),
        sa.Column("scope_id", sa.String(40), nullable=True),
        sa.Column("key", sa.String(80), nullable=False),
        sa.Column(
            "value",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("updated_by", sa.String(128), nullable=True),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_institution_settings_institution_id", "institution_settings", ["institution_id"]
    )
    op.create_index("ix_institution_settings_scope_type", "institution_settings", ["scope_type"])
    op.create_index("ix_institution_settings_scope_id", "institution_settings", ["scope_id"])
    op.create_index("ix_institution_settings_key", "institution_settings", ["key"])
    op.create_index(
        "uq_institution_settings_scope",
        "institution_settings",
        ["institution_id", "scope_type", "scope_id", "key"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_institution_settings_scope", table_name="institution_settings")
    op.drop_index("ix_institution_settings_key", table_name="institution_settings")
    op.drop_index("ix_institution_settings_scope_id", table_name="institution_settings")
    op.drop_index("ix_institution_settings_scope_type", table_name="institution_settings")
    op.drop_index(
        "ix_institution_settings_institution_id", table_name="institution_settings"
    )
    op.drop_table("institution_settings")
