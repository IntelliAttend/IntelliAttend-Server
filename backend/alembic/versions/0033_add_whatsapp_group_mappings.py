"""add whatsapp_group_mappings table

Revision ID: 0033_add_whatsapp_group_mappings
Revises: 0032_add_board_id_to_sessions
Create Date: 2026-08-19
"""

import sqlalchemy as sa

from alembic import op

revision = "0033_add_whatsapp_group_mappings"
down_revision = "0032_add_board_id_to_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "whatsapp_group_mappings",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("course_code", sa.String(20), nullable=False),
        sa.Column("section_id", sa.String(50), nullable=False),
        sa.Column("group_jid", sa.String(128), nullable=False),
        sa.Column("group_name", sa.String(200), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "created_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_wa_group_mapping_course_section",
        "whatsapp_group_mappings",
        ["course_code", "section_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_wa_group_mapping_course_section", table_name="whatsapp_group_mappings")
    op.drop_table("whatsapp_group_mappings")
