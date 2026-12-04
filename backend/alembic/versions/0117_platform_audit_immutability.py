"""Edge case #2: platform audit events are append-only at the DB level.

Revision ID: 0117_platform_audit_immutability
Revises: 0116_idempotency_keys
"""

from alembic import op

revision = "0117_platform_audit_immutability"
down_revision = "0116_idempotency_keys"
branch_labels = None
depends_on = None


TRIGGER_FN = """
CREATE OR REPLACE FUNCTION prevent_audit_mutation() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'PLATFORM_AUDIT_IMMUTABLE'
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$;
"""


def upgrade() -> None:
    op.execute(TRIGGER_FN)
    op.execute(
        """
        CREATE TRIGGER trg_platform_audit_immutable
        BEFORE UPDATE OR DELETE ON platform_audit_events
        FOR EACH ROW EXECUTE FUNCTION prevent_audit_mutation()
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'intelliattend_app') THEN
                REVOKE UPDATE, DELETE ON platform_audit_events FROM intelliattend_app;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_platform_audit_immutable ON platform_audit_events")
    op.execute("DROP FUNCTION IF EXISTS prevent_audit_mutation()")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'intelliattend_app') THEN
                GRANT UPDATE, DELETE ON platform_audit_events TO intelliattend_app;
            END IF;
        END $$;
        """
    )
