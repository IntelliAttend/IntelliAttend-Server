"""F2: database-level immutability for financial rows.

A reusable trigger compares the whole row as JSONB after removing only the
explicitly mutable lifecycle columns. Every current and FUTURE column is
immutable by default. DELETE is revoked from the application role, and UPDATE
is revoked entirely on fee_agreement_lines. Legal lifecycle transitions
(receipt cancel/reactivate, adjustment approve/reject, refund workflow mirror)
remain possible through their narrow column allowlists.

Revision ID: 0112_financial_immutability
Revises: 0111_typed_money
"""

from alembic import op

revision = "0112_financial_immutability"
down_revision = "0111_typed_money"
branch_labels = None
depends_on = None

FINANCIAL_TABLES = (
    "fee_agreement_lines",
    "fee_receipts",
    "fee_adjustments",
    "fee_refunds",
)

TRIGGER_FN = """
CREATE OR REPLACE FUNCTION prevent_financial_mutation() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    mutable text[];
BEGIN
    IF TG_TABLE_NAME = 'fee_agreement_lines' THEN
        RAISE EXCEPTION 'FINANCIAL_ROW_IMMUTABLE'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;

    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'FINANCIAL_ROW_IMMUTABLE'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;

    mutable := CASE TG_TABLE_NAME
        WHEN 'fee_receipts' THEN ARRAY['cancelled_at','cancelled_by','remarks']
        WHEN 'fee_adjustments' THEN ARRAY['approved_at','approved_by','reason']
        WHEN 'fee_refunds' THEN
            ARRAY['status','workflow_instance_id','paid_at','paid_by','updated_at']
        ELSE ARRAY[]::text[]
    END;

    IF (to_jsonb(NEW) - mutable) IS DISTINCT FROM (to_jsonb(OLD) - mutable) THEN
        RAISE EXCEPTION 'FINANCIAL_FIELD_IMMUTABLE'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$;
"""


def upgrade() -> None:
    op.execute(TRIGGER_FN)
    for table in FINANCIAL_TABLES:
        op.execute(
            f"""
            CREATE TRIGGER trg_financial_immutable
            BEFORE UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION prevent_financial_mutation()
            """
        )

    # Privilege defense-in-depth. The role is created by 0066; guard for
    # environments that have not run it yet.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'intelliattend_app') THEN
                REVOKE DELETE ON fee_agreement_lines, fee_receipts,
                    fee_adjustments, fee_refunds FROM intelliattend_app;
                REVOKE UPDATE ON fee_agreement_lines FROM intelliattend_app;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    for table in FINANCIAL_TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS trg_financial_immutable ON {table}")
    op.execute("DROP FUNCTION IF EXISTS prevent_financial_mutation()")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'intelliattend_app') THEN
                GRANT DELETE ON fee_agreement_lines, fee_receipts,
                    fee_adjustments, fee_refunds TO intelliattend_app;
                GRANT UPDATE ON fee_agreement_lines TO intelliattend_app;
            END IF;
        END $$;
        """
    )
