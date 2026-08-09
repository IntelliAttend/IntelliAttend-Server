"""add media_push_sessions table

Revision ID: a1b2c3d4e5f7
Revises: f7a8b9c0d1e2
Create Date: 2026-08-09
"""

from alembic import op
import sqlalchemy as sa

revision = "a1b2c3d4e5f7"
down_revision = "f7a8b9c0d1e2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "media_push_sessions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("media_url", sa.String(2048), nullable=False),
        sa.Column("media_type", sa.String(20), nullable=False),
        sa.Column("display_duration_seconds", sa.Integer, nullable=True),
        sa.Column("target_config", sa.JSON, nullable=False),
        sa.Column("schedule_config", sa.JSON, nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("created_by", sa.String(128), nullable=False),
        sa.Column("next_fire_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_fired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_media_push_status", "media_push_sessions", ["status"])
    op.create_index("ix_media_push_next_fire", "media_push_sessions", ["next_fire_at"])


def downgrade() -> None:
    op.drop_index("ix_media_push_next_fire", table_name="media_push_sessions")
    op.drop_index("ix_media_push_status", table_name="media_push_sessions")
    op.drop_table("media_push_sessions")
