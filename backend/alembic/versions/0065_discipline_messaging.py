"""discipline, messaging, integrations and withdrawal

The last batch of the spine, and the outward-facing surfaces.

  discipline_categories / discipline_types / discipline_records
      what a student did. An open record of an exit-blocking type stops a
      transfer certificate - the third exit gate, now computed.

  notification_channels / sms_messages / dnd_registry
      which channel delivers which event, the SMS delivery log, and the
      do-not-disturb list.

  api_keys / webhook_endpoints / webhook_deliveries
      the way in and the way out. A named, scoped, expirable API key, and
      signed outbound webhooks.

  student_withdrawals
      the last spine stage before exit.

Revision ID: 0065_discipline_messaging
Revises: 0064_student_year_k12
Create Date: 2026-11-11
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0065_discipline_messaging"
down_revision = "0064_student_year_k12"
branch_labels = None
depends_on = None


def _timestamps() -> list:
    return [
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
    ]


def upgrade() -> None:
    # ── discipline ───────────────────────────────────────────────
    op.create_table(
        "discipline_categories",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("code", sa.String(40), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_discipline_categories_institution_id", "discipline_categories", ["institution_id"]
    )
    op.create_index("ix_discipline_categories_code", "discipline_categories", ["code"])

    op.create_table(
        "discipline_types",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("category_id", sa.String(40), nullable=False),
        sa.Column("code", sa.String(40), nullable=False),
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("severity", sa.String(20), nullable=False, server_default="minor"),
        sa.Column("blocks_exit", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["category_id"], ["discipline_categories.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_discipline_types_institution_id", "discipline_types", ["institution_id"]
    )
    op.create_index("ix_discipline_types_category_id", "discipline_types", ["category_id"])
    op.create_index("ix_discipline_types_code", "discipline_types", ["code"])
    op.create_index("ix_discipline_types_severity", "discipline_types", ["severity"])

    op.create_table(
        "discipline_records",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("student_id", sa.String(128), nullable=False),
        sa.Column("type_id", sa.String(40), nullable=False),
        sa.Column("occurred_on", sa.String(20), nullable=True),
        sa.Column("details", sa.Text(), nullable=True),
        sa.Column("action_taken", sa.String(255), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by", sa.String(128), nullable=True),
        sa.Column("recorded_by", sa.String(128), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["type_id"], ["discipline_types.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_discipline_records_institution_id", "discipline_records", ["institution_id"]
    )
    op.create_index("ix_discipline_records_student_id", "discipline_records", ["student_id"])
    op.create_index("ix_discipline_records_type_id", "discipline_records", ["type_id"])
    op.create_index("ix_discipline_records_occurred_on", "discipline_records", ["occurred_on"])
    op.create_index("ix_discipline_records_status", "discipline_records", ["status"])
    op.create_index("ix_discipline_records_created_at", "discipline_records", ["created_at"])

    # ── messaging ───────────────────────────────────────────────
    op.create_table(
        "notification_channels",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("scope_type", sa.String(20), nullable=False, server_default="institution"),
        sa.Column("scope_id", sa.String(40), nullable=True),
        sa.Column("event", sa.String(60), nullable=False),
        sa.Column("channel", sa.String(20), nullable=False, server_default="app"),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("template_id", sa.String(80), nullable=True),
        sa.Column("created_by", sa.String(128), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_notification_channels_institution_id", "notification_channels", ["institution_id"]
    )
    op.create_index("ix_notification_channels_scope_id", "notification_channels", ["scope_id"])
    op.create_index("ix_notification_channels_event", "notification_channels", ["event"])

    op.create_table(
        "sms_messages",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("phone", sa.String(20), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("event", sa.String(60), nullable=True),
        sa.Column("campaign_id", sa.String(60), nullable=True),
        sa.Column("recipient_user_id", sa.String(128), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("provider", sa.String(40), nullable=True),
        sa.Column("provider_message_id", sa.String(120), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("segments", sa.Integer(), nullable=True),
        sa.Column(
            "queued_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failed_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_sms_messages_institution_id", "sms_messages", ["institution_id"])
    op.create_index("ix_sms_messages_phone", "sms_messages", ["phone"])
    op.create_index("ix_sms_messages_event", "sms_messages", ["event"])
    op.create_index("ix_sms_messages_campaign_id", "sms_messages", ["campaign_id"])
    op.create_index(
        "ix_sms_messages_recipient_user_id", "sms_messages", ["recipient_user_id"]
    )
    op.create_index("ix_sms_messages_status", "sms_messages", ["status"])
    op.create_index("ix_sms_messages_queued_at", "sms_messages", ["queued_at"])

    op.create_table(
        "dnd_registry",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("phone", sa.String(20), nullable=False),
        sa.Column("reason", sa.String(120), nullable=True),
        sa.Column("source", sa.String(60), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_by", sa.String(128), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_dnd_registry_institution_id", "dnd_registry", ["institution_id"])
    op.create_index("ix_dnd_registry_phone", "dnd_registry", ["phone"])
    op.create_index("ix_dnd_registry_created_at", "dnd_registry", ["created_at"])

    # ── integrations ─────────────────────────────────────────────
    op.create_table(
        "api_keys",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("key_prefix", sa.String(16), nullable=False),
        sa.Column("key_hash", sa.String(128), nullable=False),
        sa.Column(
            "scopes",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("request_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_by", sa.String(128), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_api_keys_institution_id", "api_keys", ["institution_id"])
    op.create_index("ix_api_keys_key_prefix", "api_keys", ["key_prefix"])
    op.create_index("ix_api_keys_key_hash", "api_keys", ["key_hash"])

    op.create_table(
        "webhook_endpoints",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("url", sa.String(500), nullable=False),
        sa.Column("secret", sa.String(128), nullable=False),
        sa.Column(
            "events",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_by", sa.String(128), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_webhook_endpoints_institution_id", "webhook_endpoints", ["institution_id"]
    )

    op.create_table(
        "webhook_deliveries",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("endpoint_id", sa.String(40), nullable=False),
        sa.Column("event_type", sa.String(80), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("response_status", sa.Integer(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["endpoint_id"], ["webhook_endpoints.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_webhook_deliveries_institution_id", "webhook_deliveries", ["institution_id"]
    )
    op.create_index("ix_webhook_deliveries_endpoint_id", "webhook_deliveries", ["endpoint_id"])
    op.create_index("ix_webhook_deliveries_event_type", "webhook_deliveries", ["event_type"])
    op.create_index("ix_webhook_deliveries_status", "webhook_deliveries", ["status"])
    op.create_index("ix_webhook_deliveries_created_at", "webhook_deliveries", ["created_at"])

    # ── withdrawal ───────────────────────────────────────────────
    op.create_table(
        "student_withdrawals",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("student_id", sa.String(128), nullable=False),
        sa.Column("category", sa.String(40), nullable=False, server_default="other"),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("last_day", sa.String(20), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="requested"),
        sa.Column(
            "workflow_code", sa.String(80), nullable=False, server_default="student.withdrawal"
        ),
        sa.Column("workflow_instance_id", sa.String(40), nullable=True),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("applied_by", sa.String(128), nullable=True),
        sa.Column("requested_by", sa.String(128), nullable=True),
        sa.Column(
            "requested_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["workflow_instance_id"], ["workflow_instances.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_student_withdrawals_institution_id", "student_withdrawals", ["institution_id"]
    )
    op.create_index("ix_student_withdrawals_student_id", "student_withdrawals", ["student_id"])
    op.create_index("ix_student_withdrawals_category", "student_withdrawals", ["category"])
    op.create_index("ix_student_withdrawals_status", "student_withdrawals", ["status"])
    op.create_index(
        "ix_student_withdrawals_workflow_code", "student_withdrawals", ["workflow_code"]
    )
    op.create_index(
        "ix_student_withdrawals_workflow_instance_id",
        "student_withdrawals",
        ["workflow_instance_id"],
    )
    op.create_index(
        "ix_student_withdrawals_requested_at", "student_withdrawals", ["requested_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_student_withdrawals_requested_at", table_name="student_withdrawals")
    op.drop_index(
        "ix_student_withdrawals_workflow_instance_id", table_name="student_withdrawals"
    )
    op.drop_index("ix_student_withdrawals_workflow_code", table_name="student_withdrawals")
    op.drop_index("ix_student_withdrawals_status", table_name="student_withdrawals")
    op.drop_index("ix_student_withdrawals_category", table_name="student_withdrawals")
    op.drop_index("ix_student_withdrawals_student_id", table_name="student_withdrawals")
    op.drop_index(
        "ix_student_withdrawals_institution_id", "student_withdrawals", ["institution_id"]
    )
    op.drop_table("student_withdrawals")

    op.drop_index("ix_webhook_deliveries_created_at", table_name="webhook_deliveries")
    op.drop_index("ix_webhook_deliveries_status", table_name="webhook_deliveries")
    op.drop_index("ix_webhook_deliveries_event_type", table_name="webhook_deliveries")
    op.drop_index("ix_webhook_deliveries_endpoint_id", table_name="webhook_deliveries")
    op.drop_index(
        "ix_webhook_deliveries_institution_id", table_name="webhook_deliveries"
    )
    op.drop_table("webhook_deliveries")

    op.drop_index("ix_webhook_endpoints_institution_id", table_name="webhook_endpoints")
    op.drop_table("webhook_endpoints")

    op.drop_index("ix_api_keys_key_hash", table_name="api_keys")
    op.drop_index("ix_api_keys_key_prefix", table_name="api_keys")
    op.drop_index("ix_api_keys_institution_id", table_name="api_keys")
    op.drop_table("api_keys")

    op.drop_index("ix_dnd_registry_created_at", table_name="dnd_registry")
    op.drop_index("ix_dnd_registry_phone", table_name="dnd_registry")
    op.drop_index("ix_dnd_registry_institution_id", table_name="dnd_registry")
    op.drop_table("dnd_registry")

    op.drop_index("ix_sms_messages_queued_at", table_name="sms_messages")
    op.drop_index("ix_sms_messages_status", table_name="sms_messages")
    op.drop_index("ix_sms_messages_recipient_user_id", table_name="sms_messages")
    op.drop_index("ix_sms_messages_campaign_id", table_name="sms_messages")
    op.drop_index("ix_sms_messages_event", table_name="sms_messages")
    op.drop_index("ix_sms_messages_phone", table_name="sms_messages")
    op.drop_index("ix_sms_messages_institution_id", table_name="sms_messages")
    op.drop_table("sms_messages")

    op.drop_index("ix_notification_channels_event", table_name="notification_channels")
    op.drop_index("ix_notification_channels_scope_id", table_name="notification_channels")
    op.drop_index(
        "ix_notification_channels_institution_id", "notification_channels", ["institution_id"]
    )
    op.drop_table("notification_channels")

    op.drop_index("ix_discipline_records_created_at", table_name="discipline_records")
    op.drop_index("ix_discipline_records_status", table_name="discipline_records")
    op.drop_index("ix_discipline_records_occurred_on", table_name="discipline_records")
    op.drop_index("ix_discipline_records_type_id", table_name="discipline_records")
    op.drop_index("ix_discipline_records_student_id", table_name="discipline_records")
    op.drop_index(
        "ix_discipline_records_institution_id", "discipline_records", ["institution_id"]
    )
    op.drop_table("discipline_records")

    op.drop_index("ix_discipline_types_severity", table_name="discipline_types")
    op.drop_index("ix_discipline_types_code", table_name="discipline_types")
    op.drop_index("ix_discipline_types_category_id", table_name="discipline_types")
    op.drop_index("ix_discipline_types_institution_id", table_name="discipline_types")
    op.drop_table("discipline_types")

    op.drop_index("ix_discipline_categories_code", table_name="discipline_categories")
    op.drop_index(
        "ix_discipline_categories_institution_id", "discipline_categories", ["institution_id"]
    )
    op.drop_table("discipline_categories")
