"""Add notification system tables.

Revision ID: 0008
Revises: 0007
Create Date: 2026-06-24
"""
from alembic import op
import sqlalchemy as sa


revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── notifications (master table) ────────────────────────────────────
    op.create_table(
        "notifications",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id"), nullable=False, index=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("source_type", sa.String(20), nullable=False),
        sa.Column("notification_type", sa.String(20), nullable=False),
        sa.Column("priority", sa.String(3), nullable=False, server_default=sa.text("'P3'")),
        sa.Column("severity", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default=sa.text("'DRAFT'")),
        sa.Column("title", sa.String(255), nullable=True),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("target_spec", sa.JSON(), nullable=True),
        sa.Column("audience_count", sa.Integer(), nullable=True),
        sa.Column("audience_hash", sa.String(64), nullable=True),
        sa.Column("requires_acknowledgement", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_by", sa.String(128), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("scheduled_at", sa.DateTime(), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("source_type IN ('admin','system','attendance','academic','placement','emergency')", name="ck_notifications_source_type"),
        sa.CheckConstraint("notification_type IN ('broadcast','emergency','attendance','academic','placement','system','chat')", name="ck_notifications_notification_type"),
        sa.CheckConstraint("priority IN ('P1','P2','P3')", name="ck_notifications_priority"),
        sa.CheckConstraint("status IN ('DRAFT','SCHEDULED','DISPATCHING','ACTIVE','EXPIRED','ARCHIVED')", name="ck_notifications_status"),
    )

    # ── notification_audience (audit snapshot) ─────────────────────────
    op.create_table(
        "notification_audience",
        sa.Column("notification_id", sa.String(36), sa.ForeignKey("notifications.id"), primary_key=True),
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id"), nullable=False),
        sa.Column("target_spec", sa.JSON(), nullable=True),
        sa.Column("total_count", sa.Integer(), nullable=False),
        sa.Column("snapshot_hash", sa.String(64), nullable=True),
        sa.Column("snapshot_taken_at", sa.DateTime(), nullable=False),
    )

    # ── notification_audience_members (P1 full list) ───────────────────
    op.create_table(
        "notification_audience_members",
        sa.Column("notification_id", sa.String(36), sa.ForeignKey("notifications.id"), primary_key=True),
        sa.Column("user_id", sa.String(128), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id"), nullable=False),
    )

    # ── notification_deliveries (per-user tracking, lazy) ──────────────
    op.create_table(
        "notification_deliveries",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id"), nullable=False, index=True),
        sa.Column("notification_id", sa.String(36), sa.ForeignKey("notifications.id"), nullable=False, index=True),
        sa.Column("user_id", sa.String(128), sa.ForeignKey("users.id"), nullable=False, index=True),
        sa.Column("channels", sa.JSON(), nullable=True),
        sa.Column("ws_status", sa.String(10), nullable=True, server_default=sa.text("'pending'")),
        sa.Column("fcm_status", sa.String(10), nullable=True, server_default=sa.text("'pending'")),
        sa.Column("board_status", sa.String(10), nullable=True, server_default=sa.text("'pending'")),
        sa.Column("acknowledged", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("acknowledged_at", sa.DateTime(), nullable=True),
        sa.Column("read", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("read_at", sa.DateTime(), nullable=True),
        sa.Column("dismissed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("dismissed_at", sa.DateTime(), nullable=True),
        sa.Column("first_delivered_at", sa.DateTime(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("ws_status IN ('pending','delivered','failed')", name="ck_deliveries_ws_status"),
        sa.CheckConstraint("fcm_status IN ('pending','delivered','failed')", name="ck_deliveries_fcm_status"),
        sa.CheckConstraint("board_status IN ('pending','delivered','failed')", name="ck_deliveries_board_status"),
    )

    # ── notification_metrics (delivery funnel counters) ─────────────────
    op.create_table(
        "notification_metrics",
        sa.Column("notification_id", sa.String(36), sa.ForeignKey("notifications.id"), primary_key=True),
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id"), nullable=False, index=True),
        sa.Column("sent_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("ws_delivered", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("fcm_sent", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("fcm_delivered", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("read_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("ack_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("dismiss_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )

    # ── notification_preferences (per-user channel opt-in) ────────────
    op.create_table(
        "notification_preferences",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(128), sa.ForeignKey("users.id"), nullable=False, index=True),
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id"), nullable=False),
        sa.Column("channel", sa.String(10), nullable=False),
        sa.Column("priority_min", sa.String(3), nullable=False, server_default=sa.text("'P3'")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("channel IN ('ws','fcm','email')", name="ck_preferences_channel"),
        sa.CheckConstraint("priority_min IN ('P1','P2','P3')", name="ck_preferences_priority_min"),
        sa.UniqueConstraint("user_id", "channel", name="uq_preferences_user_channel"),
    )

    # ── device_tokens (FCM token registry) ─────────────────────────────
    op.create_table(
        "device_tokens",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(128), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id"), nullable=False),
        sa.Column("token", sa.Text(), nullable=False),
        sa.Column("platform", sa.String(20), nullable=True),
        sa.Column("last_seen", sa.DateTime(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Index("ix_device_tokens_token", "token", unique=True),
    )

    # ── Extend stored_notifications with new columns ───────────────────
    op.add_column("stored_notifications", sa.Column("notification_id", sa.String(36), sa.ForeignKey("notifications.id"), nullable=True, index=True))
    op.add_column("stored_notifications", sa.Column("priority", sa.String(3), nullable=True))
    op.add_column("stored_notifications", sa.Column("notification_type", sa.String(20), nullable=True))
    op.add_column("stored_notifications", sa.Column("severity", sa.Integer(), nullable=True))
    op.add_column("stored_notifications", sa.Column("requires_acknowledgement", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("stored_notifications", sa.Column("acknowledged", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("stored_notifications", sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("stored_notifications", sa.Column("event_id", sa.String(36), nullable=True, index=True))


def downgrade() -> None:
    # Drop extended columns from stored_notifications
    op.drop_column("stored_notifications", "event_id")
    op.drop_column("stored_notifications", "acknowledged_at")
    op.drop_column("stored_notifications", "acknowledged")
    op.drop_column("stored_notifications", "requires_acknowledgement")
    op.drop_column("stored_notifications", "severity")
    op.drop_column("stored_notifications", "notification_type")
    op.drop_column("stored_notifications", "priority")
    op.drop_column("stored_notifications", "notification_id")

    # Drop tables
    op.drop_table("device_tokens")
    op.drop_table("notification_preferences")
    op.drop_table("notification_metrics")
    op.drop_table("notification_deliveries")
    op.drop_table("notification_audience_members")
    op.drop_table("notification_audience")
    op.drop_table("notifications")
