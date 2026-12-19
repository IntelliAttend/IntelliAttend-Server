"""Sent for Clearance: cheque return fields, receipt traceability, reasons.

Revision ID: qa0100_sent_for_clearance_cheques
Revises: qa0099_to_be_cleared_cheques
Create Date: 2026-12-08

Continues the cheque lifecycle on the existing ``cheques`` / ``cheque_events``
tables (no duplicate cheque or receipt system):

  * ``cheques`` gains the bank-return fields (returned date, reason, remarks).
    ``clearance_date`` is the cleared date and ``fee_receipt_id`` the receipt.
  * ``cheque_events`` records the return reason and the receipt id.
  * ``accounts_settings`` gains the configurable bank-return reasons.
  * ``accounts:cheque:clear`` is granted wherever ``accounts:cheque:reconcile``
    was granted.
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "qa0100_sent_for_clearance_cheques"
down_revision = "qa0099_to_be_cleared_cheques"
branch_labels = None
depends_on = None

NEW_PERMISSIONS = ("accounts:cheque:clear",)

PERMISSION_COPY = (("accounts:cheque:reconcile", "accounts:cheque:clear"),)

DEFAULT_RETURN_REASONS = [
    "Insufficient Funds",
    "Account Closed",
    "Payment Stopped",
    "Signature Mismatch",
    "Invalid Cheque",
    "Stale Cheque",
    "Refer to Drawer",
    "Other",
]


def upgrade() -> None:
    op.add_column("cheques", sa.Column("returned_date", sa.Date(), nullable=True))
    op.add_column("cheques", sa.Column("return_reason", sa.String(80), nullable=True))
    op.add_column("cheques", sa.Column("return_remarks", sa.Text(), nullable=True))
    op.create_index(
        "ix_cheques_scope_sent", "cheques", ["institution_id", "sent_for_clearance_date"]
    )
    op.add_column("cheque_events", sa.Column("return_reason", sa.String(80), nullable=True))
    op.add_column("cheque_events", sa.Column("receipt_id", sa.String(40), nullable=True))
    op.add_column(
        "accounts_settings",
        sa.Column(
            "cheque_return_reasons",
            JSONB().with_variant(sa.JSON(), "sqlite"),
            nullable=False,
            server_default=sa.text(
                "'[\"Insufficient Funds\", \"Account Closed\", \"Payment Stopped\", "
                "\"Signature Mismatch\", \"Invalid Cheque\", \"Stale Cheque\", "
                "\"Refer to Drawer\", \"Other\"]'"
            ),
        ),
    )
    _copy_custom_role_permissions()


def _copy_custom_role_permissions() -> None:
    bind = op.get_bind()
    for old_permission, new_permission in PERMISSION_COPY:
        bind.execute(
            sa.text(
                """
                INSERT INTO institution_role_permissions
                    (institution_id, role_key, permission, allowed, updated_at)
                SELECT source.institution_id, source.role_key, CAST(:new_permission AS varchar),
                       true, now()
                FROM institution_role_permissions AS source
                WHERE source.permission = :old_permission
                  AND source.allowed = true
                  AND NOT EXISTS (
                      SELECT 1 FROM institution_role_permissions AS existing
                      WHERE existing.institution_id = source.institution_id
                        AND existing.role_key = source.role_key
                        AND existing.permission = CAST(:new_permission AS varchar)
                  )
                ON CONFLICT (institution_id, role_key, permission) DO NOTHING
                """
            ),
            {"old_permission": old_permission, "new_permission": new_permission},
        )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "DELETE FROM institution_role_permissions WHERE permission IN :permissions"
        ).bindparams(sa.bindparam("permissions", expanding=True)),
        {"permissions": NEW_PERMISSIONS},
    )
    op.drop_column("accounts_settings", "cheque_return_reasons")
    op.drop_column("cheque_events", "receipt_id")
    op.drop_column("cheque_events", "return_reason")
    op.drop_index("ix_cheques_scope_sent", table_name="cheques")
    op.drop_column("cheques", "return_remarks")
    op.drop_column("cheques", "return_reason")
    op.drop_column("cheques", "returned_date")
