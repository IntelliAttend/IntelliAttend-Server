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


def _create_index(name: str, table_name: str, *columns: str, **kwargs) -> None:
    """Alembic 1.16 requires columns; legacy calls named them in the index name."""
    if not columns:
        prefix = f"ix_{table_name}_"
        column = name[len(prefix):] if name.startswith(prefix) else name.rsplit("_", 1)[-1]
        columns = (column,)
    elif isinstance(columns[0], (list, tuple)):
        columns = tuple(columns[0])
    op.create_index(name, table_name, list(columns), **kwargs)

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
    _create_index(
        "ix_discipline_categories_institution_id", table_name="discipline_categories"
    )
    _create_index("ix_discipline_categories_code", table_name="discipline_categories")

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
    _create_index(
        "ix_discipline_types_institution_id", table_name="discipline_types"
    )
    _create_index("ix_discipline_types_category_id", table_name="discipline_types")
    _create_index("ix_discipline_types_code", table_name="discipline_types")
    _create_index("ix_discipline_types_severity", table_name="discipline_types")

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
    _create_index(
        "ix_discipline_records_institution_id", table_name="discipline_records"
    )
    _create_index("ix_discipline_records_student_id", table_name="discipline_records")
    _create_index("ix_discipline_records_type_id", table_name="discipline_records")
    _create_index("ix_discipline_records_occurred_on", table_name="discipline_records")
    _create_index("ix_discipline_records_status", table_name="discipline_records")
    _create_index("ix_discipline_records_created_at", table_name="discipline_records")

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
    _create_index(
        "ix_notification_channels_institution_id", table_name="notification_channels"
    )
    _create_index("ix_notification_channels_scope_id", table_name="notification_channels")
    _create_index("ix_notification_channels_event", table_name="notification_channels")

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
    _create_index("ix_sms_messages_institution_id", table_name="sms_messages")
    _create_index("ix_sms_messages_phone", table_name="sms_messages")
    _create_index("ix_sms_messages_event", table_name="sms_messages")
    _create_index("ix_sms_messages_campaign_id", table_name="sms_messages")
    _create_index(
        "ix_sms_messages_recipient_user_id", table_name="sms_messages"
    )
    _create_index("ix_sms_messages_status", table_name="sms_messages")
    _create_index("ix_sms_messages_queued_at", table_name="sms_messages")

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
    _create_index("ix_dnd_registry_institution_id", table_name="dnd_registry")
    _create_index("ix_dnd_registry_phone", table_name="dnd_registry")
    _create_index("ix_dnd_registry_created_at", table_name="dnd_registry")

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
    _create_index("ix_api_keys_institution_id", table_name="api_keys")
    _create_index("ix_api_keys_key_prefix", table_name="api_keys")
    _create_index("ix_api_keys_key_hash", table_name="api_keys")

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
    _create_index(
        "ix_webhook_endpoints_institution_id", table_name="webhook_endpoints"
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
    _create_index(
        "ix_webhook_deliveries_institution_id", table_name="webhook_deliveries"
    )
    _create_index("ix_webhook_deliveries_endpoint_id", table_name="webhook_deliveries")
    _create_index("ix_webhook_deliveries_event_type", table_name="webhook_deliveries")
    _create_index("ix_webhook_deliveries_status", table_name="webhook_deliveries")
    _create_index("ix_webhook_deliveries_created_at", table_name="webhook_deliveries")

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
    _create_index(
        "ix_student_withdrawals_institution_id", table_name="student_withdrawals"
    )
    _create_index("ix_student_withdrawals_student_id", table_name="student_withdrawals")
    _create_index("ix_student_withdrawals_category", table_name="student_withdrawals")
    _create_index("ix_student_withdrawals_status", table_name="student_withdrawals")
    _create_index(
        "ix_student_withdrawals_workflow_code", table_name="student_withdrawals"
    )
    _create_index(
        "ix_student_withdrawals_workflow_instance_id",
        "student_withdrawals",
        "workflow_instance_id",
    )
    _create_index(
        "ix_student_withdrawals_requested_at", table_name="student_withdrawals"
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
        "ix_student_withdrawals_institution_id", table_name="student_withdrawals"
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
        "ix_notification_channels_institution_id", table_name="notification_channels"
    )
    op.drop_table("notification_channels")

    op.drop_index("ix_discipline_records_created_at", table_name="discipline_records")
    op.drop_index("ix_discipline_records_status", table_name="discipline_records")
    op.drop_index("ix_discipline_records_occurred_on", table_name="discipline_records")
    op.drop_index("ix_discipline_records_type_id", table_name="discipline_records")
    op.drop_index("ix_discipline_records_student_id", table_name="discipline_records")
    op.drop_index(
        "ix_discipline_records_institution_id", table_name="discipline_records"
    )
    op.drop_table("discipline_records")

    op.drop_index("ix_discipline_types_severity", table_name="discipline_types")
    op.drop_index("ix_discipline_types_code", table_name="discipline_types")
    op.drop_index("ix_discipline_types_category_id", table_name="discipline_types")
    op.drop_index("ix_discipline_types_institution_id", table_name="discipline_types")
    op.drop_table("discipline_types")

    op.drop_index("ix_discipline_categories_code", table_name="discipline_categories")
    op.drop_index(
        "ix_discipline_categories_institution_id", table_name="discipline_categories"
    )
    op.drop_table("discipline_categories")
