"""Instalment schedules from fee recurrence (C5).

Revision ID: 0100_fee_instalments
Revises: 0099_fee_structure_revision

fee_heads.recurrence (once | term | month | year) was stored but unused.
An agreed fee now generates a dated instalment schedule, so a school can
see when each part is due. Amounts remain allocated to fee heads for the
dues ledger; the schedule is the payment timeline, not a second truth.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0100_fee_instalments"
down_revision: str | None = "0099_fee_structure_revision"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

POLICY = "tenant_isolation"


def _insp() -> sa.Inspector:
    return sa.inspect(op.get_bind())


def upgrade() -> None:
    bind = op.get_bind()
    if "fee_instalments" not in set(_insp().get_table_names()):
        op.create_table(
            "fee_instalments",
            sa.Column("id", sa.String(40), nullable=False),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("agreement_id", sa.String(40), nullable=False),
            sa.Column("head_id", sa.String(40), nullable=True),
            sa.Column("sequence", sa.Integer(), nullable=False),
            sa.Column("due_date", sa.Date(), nullable=True),
            sa.Column("amount", sa.Float(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["agreement_id"], ["fee_agreements.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["head_id"], ["fee_heads.id"], ondelete="RESTRICT"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("agreement_id", "head_id", "sequence", name="uq_fee_instalments"),
        )
        op.create_index("ix_fee_instalments_agreement", "fee_instalments", ["agreement_id"])
        op.create_index("ix_fee_instalments_due", "fee_instalments", ["due_date"])
        op.create_index("ix_fee_instalments_institution_id", "fee_instalments", ["institution_id"])

    bind.execute(sa.text("ALTER TABLE fee_instalments ENABLE ROW LEVEL SECURITY"))
    bind.execute(sa.text("ALTER TABLE fee_instalments FORCE ROW LEVEL SECURITY"))
    bind.execute(sa.text(f"DROP POLICY IF EXISTS {POLICY} ON fee_instalments"))
    bind.execute(
        sa.text(
            f"CREATE POLICY {POLICY} ON fee_instalments FOR ALL "
            "USING ("
            "current_setting('app.current_platform', true) = 'true' "
            "OR institution_id = current_setting('app.current_institution_id', true)"
            ")"
        )
    )


def downgrade() -> None:
    op.drop_table("fee_instalments")