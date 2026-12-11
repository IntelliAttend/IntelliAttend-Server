"""Communication foundation: WhatsApp + email delivery logs.

``whatsapp_messages`` and ``email_messages`` mirror ``sms_messages`` so the
per-institution Communication quota (super-admin set, institution enforced)
can count sends per month on every external channel, and campaigns can
report per channel. Tenant-scoped with RLS, like every sibling table.

Revision ID: l6b9c4d5e6f7
Revises: k5a8d2e7f1b3
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "l6b9c4d5e6f7"
down_revision = "k5a8d2e7f1b3"
branch_labels = None
depends_on = None

_POLICY_SQL = """
CREATE POLICY tenant_isolation ON {table} FOR ALL
USING (
    current_setting('app.current_platform', true) = 'true'
    OR institution_id = current_setting('app.current_institution_id', true)
)
"""


def _enable_rls(table: str) -> None:
    bind = op.get_bind()
    bind.execute(sa.text(f"DROP POLICY IF EXISTS tenant_isolation ON {table}"))
    bind.execute(sa.text(_POLICY_SQL.format(table=table)))
    bind.execute(sa.text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
    bind.execute(sa.text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
    bind.execute(
        sa.text(
            f"CREATE INDEX IF NOT EXISTS ix_{table}_institution_id "
            f"ON {table} (institution_id)"
        )
    )


def _common_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("event", sa.String(60), nullable=True),
        sa.Column("campaign_id", sa.String(60), nullable=True),
        sa.Column("recipient_user_id", sa.String(128), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("provider", sa.String(40), nullable=True),
        sa.Column("provider_message_id", sa.String(120), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "queued_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "whatsapp_messages",
        sa.Column("phone", sa.String(20), nullable=False),
        *_common_columns(),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_whatsapp_messages_phone", "whatsapp_messages", ["phone"])
    op.create_index("ix_whatsapp_messages_event", "whatsapp_messages", ["event"])
    op.create_index("ix_whatsapp_messages_campaign_id", "whatsapp_messages", ["campaign_id"])
    op.create_index(
        "ix_whatsapp_messages_recipient_user_id", "whatsapp_messages", ["recipient_user_id"]
    )
    op.create_index("ix_whatsapp_messages_status", "whatsapp_messages", ["status"])
    op.create_index("ix_whatsapp_messages_queued_at", "whatsapp_messages", ["queued_at"])
    _enable_rls("whatsapp_messages")

    op.create_table(
        "email_messages",
        sa.Column("recipient", sa.String(320), nullable=False),
        sa.Column("subject", sa.String(300), nullable=False),
        *_common_columns(),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_email_messages_recipient", "email_messages", ["recipient"])
    op.create_index("ix_email_messages_event", "email_messages", ["event"])
    op.create_index("ix_email_messages_campaign_id", "email_messages", ["campaign_id"])
    op.create_index(
        "ix_email_messages_recipient_user_id", "email_messages", ["recipient_user_id"]
    )
    op.create_index("ix_email_messages_status", "email_messages", ["status"])
    op.create_index("ix_email_messages_queued_at", "email_messages", ["queued_at"])
    _enable_rls("email_messages")


def downgrade() -> None:
    op.drop_table("email_messages")
    op.drop_table("whatsapp_messages")
