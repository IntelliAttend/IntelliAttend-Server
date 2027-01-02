"""Fee schedule dimensions: class_level, variant and zone-based transport fees."""

from __future__ import annotations

from sqlalchemy import text

from alembic import op

revision = "qa0131_fee_schedule_dimensions"
down_revision = "qa0130_plane_separation_no_platform_roles_in_tenant"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(text("""
        ALTER TABLE fee_structures
        ADD COLUMN IF NOT EXISTS class_level VARCHAR(60),
        ADD COLUMN IF NOT EXISTS variant VARCHAR(30);
    """))
    op.execute(text("CREATE INDEX IF NOT EXISTS ix_fee_structures_class_level ON fee_structures (institution_id, class_level)"))
    op.execute(text("CREATE INDEX IF NOT EXISTS ix_fee_structures_variant ON fee_structures (institution_id, variant)"))
    op.execute(text("""
        CREATE TABLE IF NOT EXISTS transport_zones (
            id VARCHAR(40) PRIMARY KEY,
            institution_id VARCHAR(20) NOT NULL REFERENCES institutions(id) ON DELETE CASCADE,
            code VARCHAR(30) NOT NULL,
            name VARCHAR(100) NOT NULL,
            amount NUMERIC(10, 2) NOT NULL,
            villages TEXT,
            is_active BOOLEAN NOT NULL DEFAULT true,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_transport_zones_tenant_code UNIQUE (institution_id, code),
            CONSTRAINT ck_transport_zones_amount CHECK (amount >= 0)
        );
    """))
    op.execute(text("CREATE INDEX IF NOT EXISTS ix_transport_zones_institution_id ON transport_zones (institution_id)"))
    op.execute(text("ALTER TABLE transport_zones ENABLE ROW LEVEL SECURITY"))
    op.execute(text("ALTER TABLE transport_zones FORCE ROW LEVEL SECURITY"))
    op.execute(text("""
        CREATE POLICY tenant_isolation ON transport_zones FOR ALL
        USING (
            current_setting('app.current_platform', true) = 'true'
            OR institution_id = current_setting('app.current_institution_id', true)
        );
    """))
    op.execute(text("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'intelliattend_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON transport_zones TO intelliattend_app;
            END IF;
        END $$;
    """))
    op.execute(text("""
        ALTER TABLE student_profiles
        ADD COLUMN IF NOT EXISTS transport_zone_id VARCHAR(40)
        REFERENCES transport_zones(id) ON DELETE SET NULL;
    """))


def downgrade() -> None:
    op.execute(text("ALTER TABLE student_profiles DROP COLUMN IF EXISTS transport_zone_id"))
    op.execute(text("DROP TABLE IF EXISTS transport_zones"))
    op.execute(text("DROP INDEX IF EXISTS ix_fee_structures_variant"))
    op.execute(text("DROP INDEX IF EXISTS ix_fee_structures_class_level"))
    op.execute(text("ALTER TABLE fee_structures DROP COLUMN IF EXISTS variant"))
    op.execute(text("ALTER TABLE fee_structures DROP COLUMN IF EXISTS class_level"))
