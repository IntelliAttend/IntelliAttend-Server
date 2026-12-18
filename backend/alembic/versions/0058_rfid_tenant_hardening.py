"""RFID tenant hardening: tenant-scoped blacklist + institution RLS backstop

Revision ID: 0058_rfid_tenant_hardening
Revises: 0057_clean_policy_roles
Create Date: 2026-11-27

Two database-level protections for Module 1:

1. ``rfid_uid_blacklist`` is tenant-owned, so one UID must be blocked at most
   once per institution. Existing duplicates are collapsed (oldest kept)
   before the unique index is created.
2. All eleven ID-card / RFID tables get an institution-scoped RLS policy.
   Policies are fail-closed when no tenant setting is present. They are a
   backstop for least-privilege DB roles; application queries must still
   filter ``institution_id`` explicitly (the app's DB owner can bypass RLS).
"""

from alembic import op
import sqlalchemy as sa

revision = "0058_rfid_tenant_hardening"
down_revision = "0057_clean_policy_roles"
branch_labels = None
depends_on = None

MODULE_TABLES = (
    "id_card_templates",
    "id_card_orders",
    "id_cards",
    "rfid_physical_cards",
    "rfid_assignments",
    "rfid_uid_blacklist",
    "rfid_card_events",
    "rfid_zones",
    "rfid_readers",
    "rfid_access_policies",
    "rfid_tap_events",
)

POLICY_NAME = "tenant_isolation"
UNIQUE_NAME = "uq_rfid_uid_blacklist_tenant_uid"
# NULL settings evaluate to NULL (not true), so an unset tenant fails closed.
_TENANT_EXPRESSION = (
    "current_setting('app.current_user_role', true) = 'super_admin' "
    "OR institution_id = current_setting('app.current_institution_id', true)"
)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    # 1. Tenant-scoped blacklist uniqueness (collapse legacy duplicates first).
    op.execute(
        sa.text(
            "DELETE FROM rfid_uid_blacklist a USING rfid_uid_blacklist b "
            "WHERE a.id > b.id AND a.institution_id = b.institution_id AND a.uid = b.uid"
        )
    )
    op.create_index(UNIQUE_NAME, "rfid_uid_blacklist", ["institution_id", "uid"], unique=True)

    # 2. Institution-scoped RLS backstop on every Module 1 table.
    for table in MODULE_TABLES:
        op.execute(sa.text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
        op.execute(sa.text(f"DROP POLICY IF EXISTS {POLICY_NAME} ON {table}"))
        op.execute(
            sa.text(
                f"CREATE POLICY {POLICY_NAME} ON {table} FOR ALL "
                f"USING ({_TENANT_EXPRESSION}) "
                f"WITH CHECK ({_TENANT_EXPRESSION})"
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    for table in MODULE_TABLES:
        op.execute(sa.text(f"DROP POLICY IF EXISTS {POLICY_NAME} ON {table}"))
        op.execute(sa.text(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY"))
    op.drop_index(UNIQUE_NAME, table_name="rfid_uid_blacklist")
