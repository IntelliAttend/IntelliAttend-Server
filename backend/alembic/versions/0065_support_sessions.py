"""Institution-approved, time-limited platform support sessions.

Revision ID: 0065_support_sessions
Revises: 0064_audit_reason_column
Create Date: 2026-11-28

Stage C. A Super Admin requests access; an Institution Admin approves it.
The session grants access to platform-owned diagnostic metadata only — never
tenant student, staff, ID card, RFID or operational records. No impersonation.
"""

import sqlalchemy as sa
from alembic import op

revision = "0065_support_sessions"
down_revision = "0064_audit_reason_column"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "platform_support_sessions",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column(
            "institution_id", sa.String(20),
            sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True,
        ),
        sa.Column("requested_by", sa.String(128), nullable=False),
        sa.Column("requested_by_email", sa.String(255), nullable=True),
        sa.Column("reason", sa.String(200), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="PENDING"),
        sa.Column("approved_by", sa.String(128), nullable=True),
        sa.Column("scope", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("platform_support_sessions")
