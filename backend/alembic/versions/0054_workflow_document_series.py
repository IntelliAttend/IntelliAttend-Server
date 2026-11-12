"""workflow engine tables + document series

Adds the two platform services every lifecycle stage depends on:

  workflow_definitions / workflow_transitions / workflow_instances
      one approval mechanism for the whole platform. A flow is seeded data,
      not code: (from_state, action) -> to_state, with an optional capability
      gate, an SLA and a terminal flag.

  document_series
      gapless, scoped numbering for every number a school puts on paper
      (admission, receipt, invoice, certificate, transfer certificate).

Both tables carry institution_id so they are tenant-scoped like everything
else (MULTITENANCY.md D7). Columns are nullable for now, matching the
0047 -> 0049 staged NOT NULL sweep.

Revision ID: 0054_workflow_document_series
Revises: 0053_institution_clients
Create Date: 2026-11-11
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0054_workflow_document_series"
down_revision = "0053_institution_clients"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workflow_definitions",
        sa.Column("id", sa.String(80), nullable=False),
        sa.Column("module_code", sa.String(40), nullable=False),
        sa.Column("entity", sa.String(60), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("initial_state", sa.String(40), nullable=False, server_default="draft"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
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
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", name="uq_workflow_definitions_id"),
    )
    op.create_index("ix_workflow_definitions_module_code", "workflow_definitions", ["module_code"])
    op.create_index("ix_workflow_definitions_entity", "workflow_definitions", ["entity"])

    op.create_table(
        "workflow_transitions",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("workflow_code", sa.String(80), nullable=False),
        sa.Column("from_state", sa.String(40), nullable=False),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("to_state", sa.String(40), nullable=False),
        sa.Column("label", sa.String(80), nullable=False, server_default=""),
        sa.Column("required_capability", sa.String(80), nullable=True),
        sa.Column("allowed_roles", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("sla_hours", sa.Integer(), nullable=True),
        sa.Column("is_terminal", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("requires_comment", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["workflow_code"], ["workflow_definitions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "workflow_code", "from_state", "action", name="uq_workflow_transition_action"
        ),
    )
    op.create_index("ix_workflow_transitions_workflow_code", "workflow_transitions", ["workflow_code"])
    op.create_index("ix_workflow_transitions_from_state", "workflow_transitions", ["from_state"])
    op.create_index("ix_workflow_transitions_action", "workflow_transitions", ["action"])

    op.create_table(
        "workflow_instances",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("workflow_code", sa.String(80), nullable=False),
        sa.Column("entity_type", sa.String(60), nullable=False),
        sa.Column("entity_id", sa.String(80), nullable=False),
        sa.Column("state", sa.String(40), nullable=False, server_default="draft"),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column(
            "context",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column(
            "history",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
        sa.Column("created_by", sa.String(128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "state_entered_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("decided_by", sa.String(128), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["workflow_code"], ["workflow_definitions.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", name="uq_workflow_instances_id"),
    )
    op.create_index("ix_workflow_instances_institution_id", "workflow_instances", ["institution_id"])
    op.create_index("ix_workflow_instances_workflow_code", "workflow_instances", ["workflow_code"])
    op.create_index("ix_workflow_instances_entity_type", "workflow_instances", ["entity_type"])
    op.create_index("ix_workflow_instances_entity_id", "workflow_instances", ["entity_id"])
    op.create_index("ix_workflow_instances_state", "workflow_instances", ["state"])
    op.create_index("ix_workflow_instances_created_at", "workflow_instances", ["created_at"])
    op.create_index("ix_workflow_instances_due_at", "workflow_instances", ["due_at"])

    op.create_table(
        "document_series",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("series_key", sa.String(60), nullable=False),
        sa.Column("scope_chain", sa.String(120), nullable=False, server_default="default"),
        sa.Column("prefix", sa.String(20), nullable=False, server_default=""),
        sa.Column("suffix", sa.String(20), nullable=False, server_default=""),
        sa.Column("padding", sa.Integer(), nullable=False, server_default="6"),
        sa.Column("fiscal_key", sa.String(20), nullable=False, server_default=""),
        sa.Column("next_value", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("last_issued_value", sa.Integer(), nullable=True),
        sa.Column("last_issued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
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
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "institution_id",
            "series_key",
            "scope_chain",
            "fiscal_key",
            name="uq_document_series_scope",
        ),
    )
    op.create_index("ix_document_series_institution_id", "document_series", ["institution_id"])
    op.create_index("ix_document_series_series_key", "document_series", ["series_key"])


def downgrade() -> None:
    op.drop_index("ix_document_series_series_key", table_name="document_series")
    op.drop_index("ix_document_series_institution_id", table_name="document_series")
    op.drop_table("document_series")

    op.drop_index("ix_workflow_instances_due_at", table_name="workflow_instances")
    op.drop_index("ix_workflow_instances_created_at", table_name="workflow_instances")
    op.drop_index("ix_workflow_instances_state", table_name="workflow_instances")
    op.drop_index("ix_workflow_instances_entity_id", table_name="workflow_instances")
    op.drop_index("ix_workflow_instances_entity_type", table_name="workflow_instances")
    op.drop_index("ix_workflow_instances_workflow_code", table_name="workflow_instances")
    op.drop_index("ix_workflow_instances_institution_id", table_name="workflow_instances")
    op.drop_table("workflow_instances")

    op.drop_index("ix_workflow_transitions_action", table_name="workflow_transitions")
    op.drop_index("ix_workflow_transitions_from_state", table_name="workflow_transitions")
    op.drop_index("ix_workflow_transitions_workflow_code", table_name="workflow_transitions")
    op.drop_table("workflow_transitions")

    op.drop_index("ix_workflow_definitions_entity", table_name="workflow_definitions")
    op.drop_index("ix_workflow_definitions_module_code", table_name="workflow_definitions")
    op.drop_table("workflow_definitions")
