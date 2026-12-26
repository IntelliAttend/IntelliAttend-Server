"""rotate publicly derivable demo reader credentials

Revision ID: 0059_rotate_demo_readers
Revises: 0058_rfid_tenant_hardening
Create Date: 2026-11-27

Migration 0055 (via app.modules.id_cards.seed) created ACTIVE readers with
pairing_secret_hash = sha256("demo:" + device_uid). Those secrets are derivable
from public source, so any such reader is a credential nobody should trust.

This migration disables those readers and replaces the hash with an unknown,
random value. A real secret must be provisioned through the admin rotation
endpoint before the reader is enabled again. Deliberately irreversible: the
downgrade leaves the rotated state intact. Pure SQL keeps offline --sql
generation valid.
"""

import sqlalchemy as sa
from alembic import op

revision = "0059_rotate_demo_readers"
down_revision = "0058_rfid_tenant_hardening"
branch_labels = None
depends_on = None

# sha256("demo:" + device_uid) — the publicly derivable default.
_DERIVABLE = "encode(sha256(convert_to('demo:' || device_uid, 'UTF8')), 'hex')"
# Unknown, high-entropy replacement (no plaintext is recorded anywhere).
_RANDOM = (
    "encode(sha256(convert_to(md5(random()::text || clock_timestamp()::text), "
    "'UTF8')), 'hex')"
)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(
        sa.text(
            f"""
            WITH rotated AS (
                UPDATE rfid_readers
                SET status = 'DISABLED', pairing_secret_hash = {_RANDOM}
                WHERE device_uid LIKE 'demo-%'
                  AND status = 'ACTIVE'
                  AND pairing_secret_hash = {_DERIVABLE}
                RETURNING institution_id, device_uid
            )
            INSERT INTO rfid_card_events
                (institution_id, action, actor, detail, created_at)
            SELECT institution_id, 'READER_SECRET_ROTATED', 'migration:0059',
                   json_build_object('device_uid', device_uid)::json, now()
            FROM rotated
            """
        )
    )


def downgrade() -> None:
    # Credential rotation is intentionally one-way; restoring the old secret
    # would make it publicly derivable again.
    return
