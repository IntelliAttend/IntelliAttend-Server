"""domain events outbox

Adds the transactional outbox every cross-module effect will travel through:
an event is written in the same transaction as the state change it describes,
then delivered to its subscribers afterwards.

  domain_events
      id, institution_id, event_type, aggregate_type, aggregate_id, payload,
      dedupe_key (unique per tenant), status, attempts, last_error,
      occurred_at, published_at

The unique index on (institution_id, dedupe_key) makes a replayed event
impossible at the source, which is what lets subscribers be simple.

Revision ID: 0055_domain_events
Revises: 0054_workflow_document_series
Create Date: 2026-11-11
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0055_domain_events"
down_revision = "0054_workflow_document_series"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "domain_events",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("event_type", sa.String(80), nullable=False),
        sa.Column("aggregate_type", sa.String(60), nullable=False),
        sa.Column("aggregate_id", sa.String(80), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column("dedupe_key", sa.String(160), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_domain_events_institution_id", "domain_events", ["institution_id"])
    op.create_index("ix_domain_events_event_type", "domain_events", ["event_type"])
    op.create_index("ix_domain_events_aggregate_type", "domain_events", ["aggregate_type"])
    op.create_index("ix_domain_events_aggregate_id", "domain_events", ["aggregate_id"])
    op.create_index("ix_domain_events_dedupe_key", "domain_events", ["dedupe_key"])
    op.create_index("ix_domain_events_status", "domain_events", ["status"])
    op.create_index("ix_domain_events_occurred_at", "domain_events", ["occurred_at"])
    op.create_index(
        "ix_domain_events_pending", "domain_events", ["status", "occurred_at"]
    )
    op.create_index(
        "uq_domain_events_dedupe",
        "domain_events",
        ["institution_id", "dedupe_key"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_domain_events_dedupe", table_name="domain_events")
    op.drop_index("ix_domain_events_pending", table_name="domain_events")
    op.drop_index("ix_domain_events_occurred_at", table_name="domain_events")
    op.drop_index("ix_domain_events_status", table_name="domain_events")
    op.drop_index("ix_domain_events_dedupe_key", table_name="domain_events")
    op.drop_index("ix_domain_events_aggregate_id", table_name="domain_events")
    op.drop_index("ix_domain_events_aggregate_type", table_name="domain_events")
    op.drop_index("ix_domain_events_event_type", table_name="domain_events")
    op.drop_index("ix_domain_events_institution_id", table_name="domain_events")
    op.drop_table("domain_events")
