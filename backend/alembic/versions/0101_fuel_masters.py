"""Fuel masters: configurable fuel types, stations and categories.

Revision ID: qa0101_fuel_masters
Revises: qa0100_sent_for_clearance_cheques
Create Date: 2026-12-08

One small lookup table, seeded from the fuel data already recorded so the
dropdowns start populated. Payment modes stay in ``accounts_settings`` and
rates are derived from posted fuel entries - one source per kind.
"""

import sqlalchemy as sa

from alembic import op

revision = "qa0101_fuel_masters"
down_revision = "qa0100_sent_for_clearance_cheques"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "fuel_masters",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "institution_id",
            sa.String(20),
            sa.ForeignKey("institutions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("value", sa.String(120), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_by", sa.String(128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("kind IN ('TYPE','STATION','CATEGORY')", name="ck_fuel_masters_kind"),
        sa.UniqueConstraint("institution_id", "kind", "value", name="uq_fuel_masters_scope_value"),
    )
    op.create_index("ix_fuel_masters_institution_id", "fuel_masters", ["institution_id"])
    op.create_index("ix_fuel_masters_kind", "fuel_masters", ["kind"])
    op.create_index("ix_fuel_masters_scope_kind", "fuel_masters", ["institution_id", "kind"])

    bind = op.get_bind()
    # Seed from what is already recorded. md5 keeps the id deterministic so a
    # re-run (or the downgrade/upgrade cycle) cannot duplicate a value.
    bind.execute(
        sa.text(
            """
            INSERT INTO fuel_masters (id, institution_id, kind, value, is_active, sort_order, created_at, updated_at)
            SELECT DISTINCT md5(institution_id || ':TYPE:' || upper(fuel_type)),
                   institution_id, 'TYPE', upper(fuel_type), true, 0, now(), now()
            FROM fuel_entries
            WHERE institution_id IS NOT NULL AND fuel_type IS NOT NULL AND trim(fuel_type) <> ''
            ON CONFLICT (institution_id, kind, value) DO NOTHING
            """
        )
    )
    bind.execute(
        sa.text(
            """
            INSERT INTO fuel_masters (id, institution_id, kind, value, is_active, sort_order, created_at, updated_at)
            SELECT DISTINCT md5(institution_id || ':STATION:' || trim(fuel_station)),
                   institution_id, 'STATION', trim(fuel_station), true, 0, now(), now()
            FROM fuel_entries
            WHERE institution_id IS NOT NULL AND fuel_station IS NOT NULL AND trim(fuel_station) <> ''
            ON CONFLICT (institution_id, kind, value) DO NOTHING
            """
        )
    )
    bind.execute(
        sa.text(
            """
            INSERT INTO fuel_masters (id, institution_id, kind, value, is_active, sort_order, created_at, updated_at)
            SELECT DISTINCT md5(id || ':CATEGORY:FUEL'),
                   id, 'CATEGORY', 'Fuel', true, 0, now(), now()
            FROM institutions
            ON CONFLICT (institution_id, kind, value) DO NOTHING
            """
        )
    )


def downgrade() -> None:
    op.drop_index("ix_fuel_masters_scope_kind", table_name="fuel_masters")
    op.drop_index("ix_fuel_masters_kind", table_name="fuel_masters")
    op.drop_index("ix_fuel_masters_institution_id", table_name="fuel_masters")
    op.drop_table("fuel_masters")
