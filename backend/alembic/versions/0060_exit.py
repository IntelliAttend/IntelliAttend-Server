"""exit requests, clearances and documents - the end of the spine

  exit_requests    a student's request to leave, with its workflow
  exit_clearances  the gates: dues, documents, conduct. All start un-cleared.
  exit_documents   the documents issued at exit (TC, study certificate, ...)

The point of exit_clearances is that a clearance is never assumed. The dues
gate is computed from the fee ledger at the moment it is checked, so a
transfer certificate cannot be issued against an outstanding balance.

Revision ID: 0060_exit
Revises: 0059_institution_settings
Create Date: 2026-11-11
"""

import sqlalchemy as sa

from alembic import op

revision = "0060_exit"
down_revision = "0059_institution_settings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "exit_requests",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("student_id", sa.String(128), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("destination", sa.String(150), nullable=True),
        sa.Column("last_day", sa.String(20), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="requested"),
        sa.Column("workflow_code", sa.String(80), nullable=False, server_default="exit.tc"),
        sa.Column("workflow_instance_id", sa.String(40), nullable=True),
        sa.Column("requested_by", sa.String(128), nullable=True),
        sa.Column(
            "requested_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["workflow_instance_id"], ["workflow_instances.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_exit_requests_institution_id", "exit_requests", ["institution_id"])
    op.create_index("ix_exit_requests_student_id", "exit_requests", ["student_id"])
    op.create_index("ix_exit_requests_status", "exit_requests", ["status"])
    op.create_index("ix_exit_requests_workflow_code", "exit_requests", ["workflow_code"])
    op.create_index(
        "ix_exit_requests_workflow_instance_id", "exit_requests", ["workflow_instance_id"]
    )
    op.create_index("ix_exit_requests_requested_at", "exit_requests", ["requested_at"])

    op.create_table(
        "exit_clearances",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("exit_request_id", sa.String(40), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("is_cleared", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_blocking", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("cleared_by", sa.String(128), nullable=True),
        sa.Column("cleared_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["exit_request_id"], ["exit_requests.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_exit_clearances_institution_id", "exit_clearances", ["institution_id"])
    op.create_index(
        "ix_exit_clearances_exit_request_id", "exit_clearances", ["exit_request_id"]
    )
    op.create_index("ix_exit_clearances_kind", "exit_clearances", ["kind"])
    op.create_index(
        "uq_exit_clearances_kind", "exit_clearances", ["exit_request_id", "kind"], unique=True
    )

    op.create_table(
        "exit_documents",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("exit_request_id", sa.String(40), nullable=False),
        sa.Column("student_id", sa.String(128), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("number", sa.String(40), nullable=True),
        sa.Column("issued_by", sa.String(128), nullable=True),
        sa.Column(
            "issued_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", sa.String(128), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["exit_request_id"], ["exit_requests.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_exit_documents_institution_id", "exit_documents", ["institution_id"])
    op.create_index("ix_exit_documents_exit_request_id", "exit_documents", ["exit_request_id"])
    op.create_index("ix_exit_documents_student_id", "exit_documents", ["student_id"])
    op.create_index("ix_exit_documents_kind", "exit_documents", ["kind"])
    op.create_index("ix_exit_documents_number", "exit_documents", ["number"])
    op.create_index("ix_exit_documents_issued_at", "exit_documents", ["issued_at"])


def downgrade() -> None:
    op.drop_index("ix_exit_documents_issued_at", table_name="exit_documents")
    op.drop_index("ix_exit_documents_number", table_name="exit_documents")
    op.drop_index("ix_exit_documents_kind", table_name="exit_documents")
    op.drop_index("ix_exit_documents_student_id", table_name="exit_documents")
    op.drop_index("ix_exit_documents_exit_request_id", table_name="exit_documents")
    op.drop_index("ix_exit_documents_institution_id", table_name="exit_documents")
    op.drop_table("exit_documents")

    op.drop_index("uq_exit_clearances_kind", table_name="exit_clearances")
    op.drop_index("ix_exit_clearances_kind", table_name="exit_clearances")
    op.drop_index("ix_exit_clearances_exit_request_id", table_name="exit_clearances")
    op.drop_index("ix_exit_clearances_institution_id", table_name="exit_clearances")
    op.drop_table("exit_clearances")

    op.drop_index("ix_exit_requests_requested_at", table_name="exit_requests")
    op.drop_index("ix_exit_requests_workflow_instance_id", table_name="exit_requests")
    op.drop_index("ix_exit_requests_workflow_code", table_name="exit_requests")
    op.drop_index("ix_exit_requests_status", table_name="exit_requests")
    op.drop_index("ix_exit_requests_student_id", table_name="exit_requests")
    op.drop_index("ix_exit_requests_institution_id", table_name="exit_requests")
    op.drop_table("exit_requests")
