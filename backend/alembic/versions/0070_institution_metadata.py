"""institution identity metadata: legal name, type, affiliation, address, model

An institution was only an id, slug, name, code, timezone and status. Reports,
onboarding, support and the tenant console all needed the *facts* about the
customer: the full legal name, the kind of institution, the affiliation, a
postal address, a contact, and the academic model it runs.

These are identity facts, so they live on `institutions` (Layer 1 of the
institution model). Configurable variation still lives in `institution_settings`.

All columns are backfilled from existing data; no row is left blank for a
field that can be derived. The three new CHECK constraints are guarded so a
partially migrated database can still upgrade.

Revision ID: 0070_institution_metadata
Revises: 0069_tenant_lifecycle
Create Date: 2026-11-23
"""

from alembic import op

revision = "0070_institution_metadata"
down_revision = "0069_tenant_lifecycle"
branch_labels = None
depends_on = None

COLUMNS = (
    ("legal_name", "VARCHAR(255) NOT NULL DEFAULT ''"),
    ("display_name", "VARCHAR(120) NOT NULL DEFAULT ''"),
    ("institution_type", "VARCHAR(20) NOT NULL DEFAULT 'college'"),
    ("affiliation_board", "VARCHAR(120) NULL"),
    ("affiliation_code", "VARCHAR(40) NULL"),
    ("address_line1", "VARCHAR(200) NULL"),
    ("address_line2", "VARCHAR(200) NULL"),
    ("city", "VARCHAR(100) NULL"),
    ("state", "VARCHAR(100) NULL"),
    ("postal_code", "VARCHAR(20) NULL"),
    ("country", "VARCHAR(60) NOT NULL DEFAULT 'IN'"),
    ("contact_email", "VARCHAR(255) NULL"),
    ("contact_phone", "VARCHAR(40) NULL"),
    ("fiscal_year_start_month", "INTEGER NOT NULL DEFAULT 7"),
    ("progression_rule", "VARCHAR(20) NOT NULL DEFAULT 'annual_grade'"),
)

CONSTRAINTS = (
    ("ck_institutions_type", "institution_type IN ('k12', 'college', 'university', 'coaching')"),
    ("ck_institutions_progression_rule", "progression_rule IN ('annual_grade', 'credit_based')"),
    ("ck_institutions_fiscal_month", "fiscal_year_start_month BETWEEN 1 AND 12"),
)


def upgrade() -> None:
    for name, definition in COLUMNS:
        op.execute(f"ALTER TABLE institutions ADD COLUMN IF NOT EXISTS {name} {definition}")

    op.execute("UPDATE institutions SET legal_name = name WHERE legal_name = ''")
    op.execute(
        "UPDATE institutions SET display_name = COALESCE(NULLIF(code, ''), name) "
        "WHERE display_name = ''"
    )
    op.execute(
        "UPDATE institutions SET progression_rule = 'credit_based' "
        "WHERE institution_type IN ('college', 'university')"
    )

    for name, expression in CONSTRAINTS:
        op.execute(
            f"""
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint
                    WHERE conname = '{name}' AND conrelid = 'institutions'::regclass
                ) THEN
                    ALTER TABLE institutions ADD CONSTRAINT {name} CHECK ({expression});
                END IF;
            END $$;
            """
        )


def downgrade() -> None:
    for name, _ in CONSTRAINTS:
        op.execute(f"ALTER TABLE institutions DROP CONSTRAINT IF EXISTS {name}")
    for name, _ in reversed(COLUMNS):
        op.execute(f"ALTER TABLE institutions DROP COLUMN IF EXISTS {name}")
