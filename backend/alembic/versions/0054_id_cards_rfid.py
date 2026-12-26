"""id cards + RFID credential lifecycle + adaptive access zones

Revision ID: 0054_id_cards_rfid
Revises: 0053_institution_clients
Create Date: 2026-11-24

Tenant-owned tables all carry institution_id with FK + index. The physical card
UID is globally unique; active assignments are one-per-card and one-per-person
(partial unique indexes). Audit ledgers are append-only by convention; no
delete path exists in the application.
"""

import sqlalchemy as sa

from alembic import op

revision = "0054_id_cards_rfid"
down_revision = "0053_institution_clients"
branch_labels = None
depends_on = None


def _tenant_fk(column: str = "institution_id") -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], ["institutions.id"], ondelete="CASCADE")


def _pk() -> sa.Column:
    return sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True)


def _created() -> sa.Column:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
    )


def _updated() -> sa.Column:
    return sa.Column(
        "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
    )


def upgrade() -> None:
    # ── logical card ────────────────────────────────────────────────
    op.create_table(
        "id_card_templates",
        _pk(),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("code", sa.String(50), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("audience", sa.String(30), nullable=False),
        sa.Column("preview_url", sa.String(500), nullable=True),
        sa.Column("palette", sa.JSON(), nullable=True),
        sa.Column("field_layout", sa.JSON(), nullable=True),
        sa.Column("animation_preset", sa.String(50), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        _created(),
        _updated(),
        _tenant_fk(),
        sa.UniqueConstraint(
            "institution_id", "code", "version", name="uq_id_card_template_code_version"
        ),
    )
    op.create_index("ix_id_card_templates_institution_id", "id_card_templates", ["institution_id"])
    op.create_index("ix_id_card_templates_audience", "id_card_templates", ["audience"])

    op.create_table(
        "id_card_orders",
        _pk(),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("template_id", sa.BigInteger(), nullable=False),
        sa.Column("person_id", sa.String(128), nullable=False),
        sa.Column("person_role", sa.String(30), nullable=False),
        sa.Column("customisation", sa.JSON(), nullable=True),
        sa.Column("animation_id", sa.String(50), nullable=True),
        sa.Column("id_code", sa.String(50), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="ORDERED"),
        sa.Column("source", sa.String(20), nullable=False, server_default="MANUAL"),
        sa.Column("created_by", sa.String(128), nullable=True),
        _created(),
        _updated(),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["template_id"], ["id_card_templates.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("id_code", name="uq_id_card_orders_id_code"),
    )
    for col in ("institution_id", "template_id", "person_id", "id_code", "status"):
        op.create_index(f"ix_id_card_orders_{col}", "id_card_orders", [col])

    op.create_table(
        "id_cards",
        _pk(),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("order_id", sa.BigInteger(), nullable=False),
        sa.Column("person_id", sa.String(128), nullable=False),
        sa.Column("person_role", sa.String(30), nullable=False),
        sa.Column("card_number", sa.String(50), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="ISSUED"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("data_snapshot", sa.JSON(), nullable=True),
        sa.Column("artifact_url", sa.String(500), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        _created(),
        _updated(),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["order_id"], ["id_card_orders.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("institution_id", "card_number", name="uq_id_cards_card_number"),
    )
    for col in ("institution_id", "order_id", "person_id", "card_number", "status"):
        op.create_index(f"ix_id_cards_{col}", "id_cards", [col])

    # ── physical RFID credential ────────────────────────────────────
    op.create_table(
        "rfid_physical_cards",
        _pk(),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("uid", sa.String(32), nullable=False),
        sa.Column("uid_hash", sa.String(64), nullable=False),
        sa.Column("technology", sa.String(30), nullable=False, server_default="MIFARE"),
        sa.Column("printed_serial", sa.String(50), nullable=True),
        sa.Column("batch", sa.String(50), nullable=True),
        sa.Column("vendor", sa.String(100), nullable=True),
        sa.Column("state", sa.String(20), nullable=False, server_default="IN_STOCK"),
        sa.Column("acquired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        _created(),
        _updated(),
        _tenant_fk(),
        sa.UniqueConstraint("uid", name="uq_rfid_physical_cards_uid"),
    )
    for col in ("institution_id", "uid", "uid_hash", "batch", "state"):
        op.create_index(f"ix_rfid_physical_cards_{col}", "rfid_physical_cards", [col])

    op.create_table(
        "rfid_assignments",
        _pk(),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("physical_card_id", sa.BigInteger(), nullable=False),
        sa.Column("card_id", sa.BigInteger(), nullable=True),
        sa.Column("person_id", sa.String(128), nullable=False),
        sa.Column("person_role", sa.String(30), nullable=False),
        sa.Column("state", sa.String(20), nullable=False, server_default="ACTIVE"),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("assigned_by", sa.String(128), nullable=True),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("release_reason", sa.String(100), nullable=True),
        _created(),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["physical_card_id"], ["rfid_physical_cards.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["card_id"], ["id_cards.id"], ondelete="SET NULL"),
    )
    for col in ("institution_id", "physical_card_id", "card_id", "person_id", "state"):
        op.create_index(f"ix_rfid_assignments_{col}", "rfid_assignments", [col])
    op.create_index(
        "uq_rfid_assignment_active_physical",
        "rfid_assignments",
        ["physical_card_id"],
        unique=True,
        postgresql_where=sa.text("state = 'ACTIVE'"),
    )
    op.create_index(
        "uq_rfid_assignment_active_person",
        "rfid_assignments",
        ["person_id"],
        unique=True,
        postgresql_where=sa.text("state = 'ACTIVE'"),
    )

    op.create_table(
        "rfid_uid_blacklist",
        _pk(),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("uid", sa.String(32), nullable=False),
        sa.Column("uid_hash", sa.String(64), nullable=False),
        sa.Column("reason", sa.String(100), nullable=False),
        sa.Column("created_by", sa.String(128), nullable=True),
        _created(),
        _tenant_fk(),
    )
    for col in ("institution_id", "uid", "uid_hash"):
        op.create_index(f"ix_rfid_uid_blacklist_{col}", "rfid_uid_blacklist", [col])

    op.create_table(
        "rfid_card_events",
        _pk(),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("physical_card_id", sa.BigInteger(), nullable=True),
        sa.Column("assignment_id", sa.BigInteger(), nullable=True),
        sa.Column("card_id", sa.BigInteger(), nullable=True),
        sa.Column("person_id", sa.String(128), nullable=True),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("actor", sa.String(128), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("before_state", sa.String(20), nullable=True),
        sa.Column("after_state", sa.String(20), nullable=True),
        sa.Column("detail", sa.JSON(), nullable=True),
        _created(),
        _tenant_fk(),
    )
    for col in ("institution_id", "physical_card_id", "assignment_id", "card_id", "person_id", "action", "created_at"):
        op.create_index(f"ix_rfid_card_events_{col}", "rfid_card_events", [col])

    # ── adaptive access ─────────────────────────────────────────────
    op.create_table(
        "rfid_zones",
        _pk(),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("code", sa.String(50), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("zone_type", sa.String(30), nullable=False),
        sa.Column("location", sa.String(120), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        _created(),
        _updated(),
        _tenant_fk(),
        sa.UniqueConstraint("institution_id", "code", name="uq_rfid_zone_code"),
    )
    for col in ("institution_id", "zone_type"):
        op.create_index(f"ix_rfid_zones_{col}", "rfid_zones", [col])

    op.create_table(
        "rfid_readers",
        _pk(),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("device_uid", sa.String(48), nullable=False),
        sa.Column("pairing_secret_hash", sa.String(64), nullable=False),
        sa.Column("label", sa.String(80), nullable=True),
        sa.Column("zone_id", sa.BigInteger(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="ACTIVE"),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        _created(),
        _updated(),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["zone_id"], ["rfid_zones.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("device_uid", name="uq_rfid_readers_device_uid"),
    )
    for col in ("institution_id", "zone_id", "status"):
        op.create_index(f"ix_rfid_readers_{col}", "rfid_readers", [col])

    op.create_table(
        "rfid_access_policies",
        _pk(),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("zone_id", sa.BigInteger(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("allowed_roles", sa.JSON(), nullable=True),
        sa.Column("allowed_person_ids", sa.JSON(), nullable=True),
        sa.Column("days_of_week", sa.JSON(), nullable=True),
        sa.Column("allowed_from", sa.String(5), nullable=True),
        sa.Column("allowed_until", sa.String(5), nullable=True),
        sa.Column("require_active_card", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("effective_until", sa.DateTime(timezone=True), nullable=True),
        _created(),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["zone_id"], ["rfid_zones.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("zone_id", "version", name="uq_rfid_policy_zone_version"),
    )
    for col in ("institution_id", "zone_id"):
        op.create_index(f"ix_rfid_access_policies_{col}", "rfid_access_policies", [col])

    op.create_table(
        "rfid_tap_events",
        _pk(),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("reader_id", sa.BigInteger(), nullable=True),
        sa.Column("zone_id", sa.BigInteger(), nullable=True),
        sa.Column("uid", sa.String(32), nullable=False),
        sa.Column("uid_hash", sa.String(64), nullable=False),
        sa.Column("person_id", sa.String(128), nullable=True),
        sa.Column("card_id", sa.BigInteger(), nullable=True),
        sa.Column("decision", sa.String(10), nullable=False),
        sa.Column("reason", sa.String(50), nullable=False),
        sa.Column("context", sa.JSON(), nullable=True),
        sa.Column("dedupe_key", sa.String(120), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["reader_id"], ["rfid_readers.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["zone_id"], ["rfid_zones.id"], ondelete="SET NULL"),
    )
    for col in ("institution_id", "reader_id", "zone_id", "uid", "uid_hash", "person_id", "decision", "received_at"):
        op.create_index(f"ix_rfid_tap_events_{col}", "rfid_tap_events", [col])
    op.create_index(
        "ix_rfid_tap_events_tenant_uid_time",
        "rfid_tap_events",
        ["institution_id", "uid", "received_at"],
    )
    op.create_index(
        "uq_rfid_tap_dedupe",
        "rfid_tap_events",
        ["institution_id", "dedupe_key"],
        unique=True,
        postgresql_where=sa.text("dedupe_key IS NOT NULL"),
    )

    # Existing tenants keep working: activate the new shipping modules for
    # every institution already on the platform. New tenants get them from
    # the plan catalog. No tenant-specific code path is introduced.
    for code in ("id_cards", "rfid_access"):
        op.execute(
            sa.text(
                """
                INSERT INTO institution_modules
                    (institution_id, module_code, enabled, plan_code, config, activated_at)
                SELECT id, :code, true, NULL, '{}', now()
                FROM institutions
                ON CONFLICT (institution_id, module_code) DO NOTHING
                """
            ).bindparams(code=code)
        )


def downgrade() -> None:
    for table in (
        "rfid_tap_events",
        "rfid_access_policies",
        "rfid_readers",
        "rfid_zones",
        "rfid_card_events",
        "rfid_uid_blacklist",
        "rfid_assignments",
        "rfid_physical_cards",
        "id_cards",
        "id_card_orders",
        "id_card_templates",
    ):
        op.drop_table(table)
