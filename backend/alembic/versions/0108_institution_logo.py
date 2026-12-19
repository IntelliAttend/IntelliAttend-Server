"""Institution logo URL (per-institute branding on printed documents).

Revision ID: qa0108_institution_logo
Revises: qa0107_voucher_number_mode
Create Date: 2026-12-16

The URL (or bundled asset filename) is taken from the institution's own
profile, so every tenant prints its own school/college logo on vouchers
and receipts. Nullable: tenants without a logo fall back to the
IntelliAttend mark.
"""

import sqlalchemy as sa

from alembic import op

revision = "qa0108_institution_logo"
down_revision = "qa0107_voucher_number_mode"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "institutions",
        sa.Column("logo_url", sa.String(500), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("institutions", "logo_url")
