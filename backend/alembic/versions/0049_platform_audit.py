"""platform audit ledger

Revision ID: 0049_platform_audit
Revises: 0048_academic_terms_calendar
Create Date: 2026-11-09
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0049_platform_audit"
down_revision = "0048_academic_terms_calendar"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "platform_audit_events",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("actor_id", sa.String(128), nullable=False),
        sa.Column("actor_email", sa.String(255), nullable=True),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("action", sa.String(60), nullable=False),
        sa.Column("detail", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_platform_audit_actor", "platform_audit_events", ["actor_id"])
    op.create_index("ix_platform_audit_tenant", "platform_audit_events", ["institution_id"])
    op.create_index("ix_platform_audit_action", "platform_audit_events", ["action"])
    op.create_index("ix_platform_audit_created", "platform_audit_events", ["created_at"])


def downgrade() -> None:
    op.drop_table("platform_audit_events")
