"""Institution profile expansion and single-source-of-truth branding/watermark columns.

Expand-and-contract only: nullable or safe-defaulted additive columns on
institutions; no drops, no renames, no RLS policy changes.
"""

from __future__ import annotations

from alembic import op

revision = "qa0122_institution_branding_profile"
down_revision = "qa0130_plane_separation_no_platform_roles_in_tenant"
branch_labels = None
depends_on = None

_UP = """
ALTER TABLE public.institutions
    ADD COLUMN IF NOT EXISTS motto character varying(200),
    ADD COLUMN IF NOT EXISTS managing_trust_name character varying(255),
    ADD COLUMN IF NOT EXISTS established_year integer,
    ADD COLUMN IF NOT EXISTS website_url character varying(300),
    ADD COLUMN IF NOT EXISTS district character varying(120),
    ADD COLUMN IF NOT EXISTS admissions_phone character varying(40),
    ADD COLUMN IF NOT EXISTS whatsapp_number character varying(40),
    ADD COLUMN IF NOT EXISTS official_codes jsonb NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS primary_color character varying(7),
    ADD COLUMN IF NOT EXISTS institution_banner_storage_path character varying(500),
    ADD COLUMN IF NOT EXISTS banner_url character varying(500),
    ADD COLUMN IF NOT EXISTS watermark_mode character varying(16) NOT NULL DEFAULT 'auto',
    ADD COLUMN IF NOT EXISTS watermark_opacity integer NOT NULL DEFAULT 16,
    ADD COLUMN IF NOT EXISTS watermark_placement character varying(16) NOT NULL DEFAULT 'center',
    ADD COLUMN IF NOT EXISTS watermark_apply_to jsonb NOT NULL DEFAULT
        '{"receipts": true, "vouchers": true, "admissions": true, "certificates": true, "id_cards": false}'::jsonb,
    ADD COLUMN IF NOT EXISTS watermark_auto_storage_path character varying(500),
    ADD COLUMN IF NOT EXISTS watermark_custom_storage_path character varying(500),
    ADD COLUMN IF NOT EXISTS watermark_url character varying(500);

DO $$ BEGIN
    ALTER TABLE public.institutions
        ADD CONSTRAINT ck_institutions_watermark_mode
        CHECK (watermark_mode IN ('auto', 'custom', 'text', 'off'));
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    ALTER TABLE public.institutions
        ADD CONSTRAINT ck_institutions_watermark_opacity
        CHECK (watermark_opacity BETWEEN 8 AND 30);
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    ALTER TABLE public.institutions
        ADD CONSTRAINT ck_institutions_watermark_placement
        CHECK (watermark_placement IN ('center', 'tiled'));
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- Backfill stable (non-expiring) logo URLs for tenants that already uploaded a
-- logo through the profile endpoint before this migration.
UPDATE public.institutions AS i
SET logo_url = '/api/v1/public/branding/' || i.id || '/logo'
WHERE (i.logo_url IS NULL OR i.logo_url = '')
  AND EXISTS (
      SELECT 1 FROM public.institution_settings AS s
      WHERE s.institution_id = i.id
        AND s.scope_type = 'institution'
        AND s.key = 'institution_logo_storage_path'
        AND COALESCE(s.value::text, '') NOT IN ('', '""')
  );
"""


def upgrade() -> None:
    op.execute(_UP)


def downgrade() -> None:
    # Expand-and-contract: downgrade intentionally leaves additive columns in place.
    pass
