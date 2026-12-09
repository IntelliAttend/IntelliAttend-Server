"""Fee structures can be revised (C4).

Revision ID: 0099_fee_structure_revision
Revises: 0098_fee_selected_state

A school may change a fee. The old structure is closed (is_active=false,
effective_to set) and a new version is created. Existing FeeAgreement rows
keep their snapshot, so what a student already agreed to never changes.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0099_fee_structure_revision"
down_revision: str | None = "0098_fee_selected_state"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _insp() -> sa.Inspector:
    return sa.inspect(op.get_bind())


def upgrade() -> None:
    cols = {c["name"] for c in _insp().get_columns("fee_structures")}
    if "version" not in cols:
        op.add_column("fee_structures", sa.Column("version", sa.Integer(), nullable=False, server_default="1"))
    if "effective_from" not in cols:
        op.add_column("fee_structures", sa.Column("effective_from", sa.Date(), nullable=True))
    if "effective_to" not in cols:
        op.add_column("fee_structures", sa.Column("effective_to", sa.Date(), nullable=True))
    if "superseded_by_id" not in cols:
        op.add_column("fee_structures", sa.Column("superseded_by_id", sa.String(40), nullable=True))
        op.create_foreign_key(
            "fk_fee_structures_superseded_by", "fee_structures", "fee_structures",
            ["superseded_by_id"], ["id"], ondelete="SET NULL",
        )


def downgrade() -> None:
    op.drop_constraint("fk_fee_structures_superseded_by", "fee_structures", type_="foreignkey")
    for col in ("superseded_by_id", "effective_to", "effective_from", "version"):
        op.drop_column("fee_structures", col)