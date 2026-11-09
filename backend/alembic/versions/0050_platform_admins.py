"""platform operator identity (separate from school users)

Revision ID: 0050_platform_admins
Revises: 0049_platform_audit
Create Date: 2026-11-09
"""

import sqlalchemy as sa

from alembic import op

revision = "0050_platform_admins"
down_revision = "0049_platform_audit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "platform_admins",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("firebase_uid", sa.String(128), nullable=False),
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default=sa.text("'active'")),
        sa.Column("mfa_enrolled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("status IN ('active', 'suspended')", name="ck_platform_admins_status"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("email", name="uq_platform_admins_email"),
        sa.UniqueConstraint("firebase_uid", name="uq_platform_admins_firebase_uid"),
    )


def downgrade() -> None:
    op.drop_table("platform_admins")
