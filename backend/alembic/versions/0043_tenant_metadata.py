"""tenant registry metadata: slug, timezone, isolation_mode, domains

The `institutions` row was a name and a status. The tenant contract (D8, D9,
§8.5) needs a DNS slug, a timezone for tenant-local time, and an isolation
mode. Host names move out of `institutions.domain` into `institution_domains`
so one tenant can own the default `{slug}.intelliattend.app` host plus any
verified vanity domains.

Revision ID: 0043_tenant_metadata
Revises: 0042
Create Date: 2026-11-08
"""

import sqlalchemy as sa

from alembic import op

revision = "0043_tenant_metadata"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # --- institutions: the tenant registry becomes real -------------------
    op.execute("ALTER TABLE institutions ADD COLUMN IF NOT EXISTS slug VARCHAR(40)")
    op.execute("ALTER TABLE institutions ADD COLUMN IF NOT EXISTS timezone VARCHAR(50)")
    op.execute("ALTER TABLE institutions ADD COLUMN IF NOT EXISTS isolation_mode VARCHAR(10)")

    # Backfill. Existing tenant ids are NOT guaranteed to be slug-safe: a
    # real production copy carried `mrcet_001` and several `test_*` rows,
    # which violate the DNS-style slug check added below. Derive a slug
    # instead of assuming the id already is one.
    op.execute(
        """
        UPDATE institutions
        SET slug = left(
            regexp_replace(regexp_replace(lower(id), '[^a-z0-9]+', '-', 'g'), '^-+', ''),
            27
        )
        WHERE slug IS NULL OR slug !~ '^[a-z][a-z0-9-]{2,31}$'
        """
    )
    op.execute(
        """
        UPDATE institutions
        SET slug = slug || '-' || substring(md5(id) from 1 for 4)
        WHERE EXISTS (
            SELECT 1 FROM institutions other
            WHERE other.slug = institutions.slug AND other.id <> institutions.id
        )
        """
    )
    op.execute(
        "UPDATE institutions SET slug = slug || '-inst' "
        "WHERE length(slug) < 3"
    )
    op.execute("UPDATE institutions SET timezone = 'Asia/Kolkata' WHERE timezone IS NULL")
    op.execute("UPDATE institutions SET isolation_mode = 'pool' WHERE isolation_mode IS NULL")

    op.execute("ALTER TABLE institutions ALTER COLUMN slug SET NOT NULL")
    op.execute("ALTER TABLE institutions ALTER COLUMN timezone SET NOT NULL")
    op.execute("ALTER TABLE institutions ALTER COLUMN isolation_mode SET NOT NULL")
    op.execute("ALTER TABLE institutions ALTER COLUMN timezone SET DEFAULT 'Asia/Kolkata'")
    op.execute("ALTER TABLE institutions ALTER COLUMN isolation_mode SET DEFAULT 'pool'")

    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_institutions_slug ON institutions (slug)"
    )

    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'ck_institutions_slug_format'
                  AND conrelid = 'institutions'::regclass
            ) THEN
                ALTER TABLE institutions
                    ADD CONSTRAINT ck_institutions_slug_format
                    CHECK (slug ~ '^[a-z][a-z0-9-]{2,31}$');
            END IF;
        END $$;
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'ck_institutions_isolation_mode'
                  AND conrelid = 'institutions'::regclass
            ) THEN
                ALTER TABLE institutions
                    ADD CONSTRAINT ck_institutions_isolation_mode
                    CHECK (isolation_mode IN ('pool', 'dedicated'));
            END IF;
        END $$;
        """
    )

    # The status check was created singular; the model and the rest of the
    # schema use the plural table-prefixed form.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'ck_institution_status'
                  AND conrelid = 'institutions'::regclass
            ) AND NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'ck_institutions_status'
                  AND conrelid = 'institutions'::regclass
            ) THEN
                ALTER TABLE institutions
                    RENAME CONSTRAINT ck_institution_status TO ck_institutions_status;
            END IF;
        END $$;
        """
    )

    # --- institution_domains ---------------------------------------------
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS institution_domains (
            id              VARCHAR(40) PRIMARY KEY,
            institution_id  VARCHAR(20) NOT NULL
                                REFERENCES institutions(id) ON DELETE CASCADE,
            domain          VARCHAR(253) NOT NULL,
            is_primary      BOOLEAN NOT NULL DEFAULT FALSE,
            verified_at     TIMESTAMPTZ NULL,
            tls_status      VARCHAR(20) NOT NULL DEFAULT 'pending',
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_institution_domains_domain UNIQUE (domain),
            CONSTRAINT ck_institution_domains_tls_status
                CHECK (tls_status IN ('pending', 'issued', 'failed'))
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_institution_domains_institution "
        "ON institution_domains (institution_id)"
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_institution_domains_primary "
        "ON institution_domains (institution_id) WHERE is_primary"
    )

    # Every tenant gets the default hostname that wildcard DNS/TLS covers.
    op.execute(
        """
        INSERT INTO institution_domains
            (id, institution_id, domain, is_primary, verified_at, tls_status, created_at)
        SELECT
            'dom_' || i.slug || '_default',
            i.id,
            i.slug || '.intelliattend.app',
            TRUE,
            now(),
            'pending',
            now()
        FROM institutions i
        WHERE NOT EXISTS (
            SELECT 1 FROM institution_domains d
            WHERE d.institution_id = i.id AND d.is_primary
        )
        ON CONFLICT (domain) DO NOTHING
        """
    )

    # Preserve the pre-existing single `institutions.domain` value as a
    # vanity hostname, unverified until the DNS TXT check runs.
    op.execute(
        """
        INSERT INTO institution_domains
            (id, institution_id, domain, is_primary, verified_at, tls_status, created_at)
        SELECT
            'dom_' || i.slug || '_legacy',
            i.id,
            lower(btrim(i.domain)),
            FALSE,
            NULL,
            'pending',
            now()
        FROM institutions i
        WHERE i.domain IS NOT NULL
          AND btrim(i.domain) <> ''
          AND i.domain ~ '^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$'
          AND NOT EXISTS (
              SELECT 1 FROM institution_domains d
              WHERE d.domain = lower(btrim(i.domain))
          )
        ON CONFLICT (domain) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS institution_domains")
    op.execute("ALTER TABLE institutions DROP CONSTRAINT IF EXISTS ck_institutions_isolation_mode")
    op.execute("ALTER TABLE institutions DROP CONSTRAINT IF EXISTS ck_institutions_slug_format")
    op.execute("DROP INDEX IF EXISTS uq_institutions_slug")
    op.execute("ALTER TABLE institutions DROP COLUMN IF EXISTS isolation_mode")
    op.execute("ALTER TABLE institutions DROP COLUMN IF EXISTS timezone")
    op.execute("ALTER TABLE institutions DROP COLUMN IF EXISTS slug")
