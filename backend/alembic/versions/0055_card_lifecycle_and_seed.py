"""align card lifecycle states, remove expiry and seed reference access data

Revision ID: 0055_card_lifecycle_and_seed
Revises: 0054_id_cards_rfid
Create Date: 2026-11-26

The applied 0054 schema is preserved: no table or column is dropped. Existing
legacy order states are renamed in place, stale valid_until values are cleared,
and missing reference rows are inserted idempotently.
"""

import sqlalchemy as sa

from alembic import op

from app.modules.id_cards.seed import seed_reference_data

revision = "0055_card_lifecycle_and_seed"
down_revision = "0054_id_cards_rfid"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text("UPDATE id_card_orders SET status = 'PENDING' WHERE status = 'ORDERED'")
    )
    op.execute(
        sa.text("UPDATE id_card_orders SET status = 'GENERATED' WHERE status = 'PRODUCED'")
    )
    # Cards never expire; keep the column for compatibility but stop using it.
    op.execute(sa.text("UPDATE id_cards SET valid_until = NULL WHERE valid_until IS NOT NULL"))
    seed_reference_data(op.get_bind(), "mrcet")


def downgrade() -> None:
    # Do not delete reference rows: they may have been customised or used.
    op.execute(
        sa.text("UPDATE id_card_orders SET status = 'ORDERED' WHERE status = 'PENDING'")
    )
    op.execute(
        sa.text("UPDATE id_card_orders SET status = 'PRODUCED' WHERE status = 'GENERATED'")
    )
