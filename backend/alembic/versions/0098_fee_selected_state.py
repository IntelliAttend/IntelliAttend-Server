"""Rename the misleading fee_agreed workflow state to fee_selected (B4).

Revision ID: 0098_fee_selected_state
Revises: 0097_admission_year_batch

At this step the admission records which fee structure was chosen. The actual
FeeAgreement row is created later, at enrolment, by the admission.committed
subscriber. Naming the state "fee_agreed" claimed something that had not
happened. "fee_selected" states what is true.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0098_fee_selected_state"
down_revision: str | None = "0097_admission_year_batch"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text("UPDATE workflow_transitions SET from_state='fee_selected' WHERE from_state='fee_agreed'")
    )
    bind.execute(
        sa.text("UPDATE workflow_transitions SET to_state='fee_selected' WHERE to_state='fee_agreed'")
    )
    bind.execute(
        sa.text("UPDATE workflow_instances SET state='fee_selected' WHERE state='fee_agreed'")
    )
    bind.execute(
        sa.text("UPDATE admissions SET state='fee_selected' WHERE state='fee_agreed'")
    )


def downgrade() -> None:
    bind = op.get_bind()
    for table in ("workflow_transitions", "workflow_instances", "admissions"):
        column = "state" if table != "workflow_transitions" else None
        if column:
            bind.execute(sa.text(f"UPDATE {table} SET {column}='fee_agreed' WHERE {column}='fee_selected'"))
        else:
            bind.execute(sa.text(f"UPDATE {table} SET from_state='fee_agreed' WHERE from_state='fee_selected'"))
            bind.execute(sa.text(f"UPDATE {table} SET to_state='fee_agreed' WHERE to_state='fee_selected'"))
