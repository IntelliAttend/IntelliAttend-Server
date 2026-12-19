"""To Be Cleared Cheques: student/firm/receipt links, clearance submission fields.

Revision ID: qa0099_to_be_cleared_cheques
Revises: qa0098_fuel_entry_module
Create Date: 2026-12-08

Extends the existing ``cheques`` register (no duplicate cheque table) so a fee
cheque received from a student can be tracked through clearance:

  * ``fee_receipt_id`` links the cheque to the fee receipt that took the money
  * ``firm_id`` links the billing family (``fee_firms``)
  * acknowledgement, narration, sent-for-clearance and expected-clearance dates
  * the status check gains RECEIVED / PENDING_CLEARANCE / ON_HOLD
    (``TO_BE_CLEARED`` is kept as the legacy alias used by voucher cheques)

``cheque_events`` (append-only history) gains the clearance submission date.
New granular cheque permissions are copied from the existing cheque/accounts
grants so no role loses access.
"""

import sqlalchemy as sa

from alembic import op

revision = "qa0099_to_be_cleared_cheques"
down_revision = "qa0098_fuel_entry_module"
branch_labels = None
depends_on = None

NEW_PERMISSIONS = (
    "accounts:cheque:view",
    "accounts:cheque:submit",
    "accounts:cheque:export",
)

PERMISSION_COPY = (
    ("accounts:cheque:reconcile", "accounts:cheque:view"),
    ("accounts:cheque:reconcile", "accounts:cheque:submit"),
    ("accounts:view", "accounts:cheque:view"),
    ("accounts:report:export", "accounts:cheque:export"),
)

OLD_STATUS_CHECK = (
    "status IN ('TO_BE_CLEARED','SENT_FOR_CLEARANCE','CLEARED','BOUNCED','CANCELLED')"
)
NEW_STATUS_CHECK = (
    "status IN ('RECEIVED','PENDING_CLEARANCE','TO_BE_CLEARED','SENT_FOR_CLEARANCE',"
    "'CLEARED','BOUNCED','CANCELLED','ON_HOLD')"
)


def upgrade() -> None:
    op.add_column(
        "cheques",
        sa.Column("firm_id", sa.String(40), nullable=True),
    )
    op.create_foreign_key(
        "fk_cheques_firm", "cheques", "fee_firms", ["firm_id"], ["id"], ondelete="SET NULL"
    )
    op.add_column("cheques", sa.Column("student_id", sa.String(128), nullable=True))
    op.add_column("cheques", sa.Column("fee_receipt_id", sa.String(40), nullable=True))
    op.create_foreign_key(
        "fk_cheques_fee_receipt",
        "cheques",
        "fee_receipts",
        ["fee_receipt_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("cheques", sa.Column("acknowledgement_number", sa.String(60), nullable=True))
    op.add_column("cheques", sa.Column("acknowledgement_date", sa.Date(), nullable=True))
    op.add_column("cheques", sa.Column("narration", sa.Text(), nullable=True))
    op.add_column("cheques", sa.Column("sent_for_clearance_date", sa.Date(), nullable=True))
    op.add_column("cheques", sa.Column("expected_clearance_date", sa.Date(), nullable=True))
    op.add_column("cheques", sa.Column("updated_by", sa.String(128), nullable=True))

    op.drop_constraint("ck_cheques_status", "cheques", type_="check")
    op.create_check_constraint("ck_cheques_status", "cheques", NEW_STATUS_CHECK)

    op.create_index(
        "ix_cheques_scope_status_date", "cheques", ["institution_id", "status", "cheque_date"]
    )
    op.create_index("ix_cheques_scope_firm", "cheques", ["institution_id", "firm_id"])
    op.create_index("ix_cheques_scope_receipt", "cheques", ["institution_id", "fee_receipt_id"])
    op.create_index("ix_cheques_student", "cheques", ["student_id"])

    op.add_column("cheque_events", sa.Column("submission_date", sa.Date(), nullable=True))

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
    op.drop_column("cheque_events", "submission_date")
    op.drop_index("ix_cheques_student", table_name="cheques")
    op.drop_index("ix_cheques_scope_receipt", table_name="cheques")
    op.drop_index("ix_cheques_scope_firm", table_name="cheques")
    op.drop_index("ix_cheques_scope_status_date", table_name="cheques")
    op.drop_constraint("ck_cheques_status", "cheques", type_="check")
    op.create_check_constraint("ck_cheques_status", "cheques", OLD_STATUS_CHECK)
    for fk, table in (
        ("fk_cheques_fee_receipt", "cheques"),
        ("fk_cheques_firm", "cheques"),
    ):
        op.drop_constraint(fk, table, type_="foreignkey")
    for name in (
        "updated_by",
        "expected_clearance_date",
        "sent_for_clearance_date",
        "narration",
        "acknowledgement_date",
        "acknowledgement_number",
        "fee_receipt_id",
        "student_id",
        "firm_id",
    ):
        op.drop_column("cheques", name)
