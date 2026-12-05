"""F2 Step 4: academic term lifecycle state machine and delete guards.

Adds an explicit status to academic_terms, backfills it from dates (covering
today -> active even when source is convention), enforces forward-only
transitions and blocks DELETE of non-draft terms. This protects the five
ON DELETE SET NULL FKs that previously orphaned historical links silently.

Revision ID: 0115_academic_term_lifecycle
Revises: 0114_entitlement_access_modes
"""

import sqlalchemy as sa

from alembic import op

revision = "0115_academic_term_lifecycle"
down_revision = "0114_entitlement_access_modes"
branch_labels = None
depends_on = None


TRIGGER_FN = """
CREATE OR REPLACE FUNCTION enforce_academic_term_lifecycle() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    old_rank int;
    new_rank int;
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.status <> 'draft' THEN
            RAISE EXCEPTION 'ACADEMIC_TERM_DELETE_BLOCKED'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        RETURN OLD;
    END IF;

    IF NEW.status IS DISTINCT FROM OLD.status THEN
        old_rank := CASE OLD.status
            WHEN 'draft' THEN 1 WHEN 'active' THEN 2
            WHEN 'closing' THEN 3 WHEN 'archived' THEN 4 END;
        new_rank := CASE NEW.status
            WHEN 'draft' THEN 1 WHEN 'active' THEN 2
            WHEN 'closing' THEN 3 WHEN 'archived' THEN 4 END;
        IF new_rank IS NULL OR old_rank IS NULL OR new_rank < old_rank THEN
            RAISE EXCEPTION 'ACADEMIC_TERM_ILLEGAL_TRANSITION'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
"""


def upgrade() -> None:
    op.add_column(
        "academic_terms",
        sa.Column("status", sa.String(length=20), nullable=True),
    )
    # Covering today is ACTIVE regardless of `source`; future terms are draft;
    # ended terms are archived; unbounded/dates-unknown terms are draft.
    op.execute(
        """
        UPDATE academic_terms SET status = CASE
            WHEN starts_on IS NOT NULL AND ends_on IS NOT NULL
                 AND starts_on <= CURRENT_DATE AND CURRENT_DATE <= ends_on THEN 'active'
            WHEN ends_on IS NOT NULL AND ends_on < CURRENT_DATE THEN 'archived'
            WHEN starts_on IS NOT NULL AND starts_on > CURRENT_DATE THEN 'draft'
            ELSE 'draft'
        END
        """
    )
    op.alter_column("academic_terms", "status", existing_type=sa.String(length=20), nullable=False)
    op.execute(
        """
        ALTER TABLE academic_terms ADD CONSTRAINT ck_academic_terms_status
        CHECK (status IN ('draft','active','closing','archived'))
        """
    )
    op.execute("DROP INDEX IF EXISTS uq_academic_terms_current")
    op.execute(TRIGGER_FN)
    op.execute(
        """
        CREATE TRIGGER trg_academic_term_lifecycle
        BEFORE UPDATE OR DELETE ON academic_terms
        FOR EACH ROW EXECUTE FUNCTION enforce_academic_term_lifecycle()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_academic_term_lifecycle ON academic_terms")
    op.execute("DROP FUNCTION IF EXISTS enforce_academic_term_lifecycle()")
    op.execute("DROP CONSTRAINT IF EXISTS ck_academic_terms_status ON academic_terms")
    op.drop_column("academic_terms", "status")
