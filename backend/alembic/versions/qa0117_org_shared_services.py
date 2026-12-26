"""Phase 3: shared services bridge, cross-wing origins and fee settlement ledger.

Revision ID: qa0117_org_shared_services
Revises: qa0116_org_cost_allocations

Defensive/idempotent DDL. Existing RLS policies on existing tables are NOT
modified; only the NEW transport_passengers table gets the standard 0066 policy.
fee_receipts is untouched (prevent_financial_mutation remains intact).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "qa0117_org_shared_services"
down_revision = "qa0116_org_cost_allocations"
branch_labels = None
depends_on = None

RUNTIME_ROLE = "intelliattend_app"
NEW_TABLES = (
    "org_shared_services",
    "transport_passengers",
    "fee_receipt_allocations",
    "org_settlement_transfers",
)


def _insp():
    return sa.inspect(op.get_bind())


def _tables() -> set[str]:
    return set(_insp().get_table_names())


def _cols(table: str) -> set[str]:
    return {c["name"] for c in _insp().get_columns(table)}


def _constraints(table: str) -> set[str]:
    insp = _insp()
    names = set()
    for getter in (insp.get_check_constraints, insp.get_foreign_keys, insp.get_unique_constraints):
        for row in getter(table):
            if row.get("name"):
                names.add(row["name"])
    return names


def _add_foreign_key(table: str, name: str, column: str, target: str, target_col: str = "id", ondelete: str = "RESTRICT") -> None:
    if name not in _constraints(table):
        op.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT {name} "
            f"FOREIGN KEY ({column}) REFERENCES {target}({target_col}) ON DELETE {ondelete}"
        )


def _add_check(table: str, name: str, expr: str) -> None:
    if name not in _constraints(table):
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({expr})")


def upgrade() -> None:
    bind = op.get_bind()
    tables = _tables()

    if "org_shared_services" not in tables:
        op.create_table(
            "org_shared_services",
            sa.Column("id", sa.String(64), nullable=False),
            sa.Column("organization_id", sa.String(64), nullable=False),
            sa.Column("service_domain", sa.String(32), nullable=False),
            sa.Column("provider_institution_id", sa.String(64), nullable=False),
            sa.Column("consumer_institution_id", sa.String(64), nullable=False),
            sa.Column("status", sa.String(32), server_default="active", nullable=False),
            sa.Column("billing_mode", sa.String(32), server_default="wing_collected", nullable=False),
            sa.Column("created_by", sa.String(128), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
    _add_foreign_key("org_shared_services", "fk_org_shared_services_organization", "organization_id", "organizations", ondelete="CASCADE")
    _add_foreign_key("org_shared_services", "fk_org_shared_services_provider", "provider_institution_id", "institutions")
    _add_foreign_key("org_shared_services", "fk_org_shared_services_consumer", "consumer_institution_id", "institutions")
    _add_check("org_shared_services", "ck_org_shared_service_domain", "service_domain IN ('transport', 'hostel', 'kitchen', 'stores')")
    _add_check("org_shared_services", "ck_org_shared_service_status", "status IN ('active', 'suspended', 'revoked')")
    _add_check("org_shared_services", "ck_org_shared_service_billing", "billing_mode IN ('wing_collected', 'provider_direct')")
    _add_check("org_shared_services", "ck_org_shared_service_distinct", "provider_institution_id <> consumer_institution_id")
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_org_shared_service_pair ON org_shared_services "
        "(organization_id, service_domain, provider_institution_id, consumer_institution_id)"
    )
    for name, col in (
        ("ix_org_shared_services_organization_id", "organization_id"),
        ("ix_org_shared_services_provider_institution_id", "provider_institution_id"),
        ("ix_org_shared_services_consumer_institution_id", "consumer_institution_id"),
    ):
        if name not in {i["name"] for i in _insp().get_indexes("org_shared_services") if i.get("name")}:
            op.create_index(name, "org_shared_services", [col])

    if "transport_passengers" not in tables:
        op.create_table(
            "transport_passengers",
            sa.Column("id", sa.String(64), nullable=False),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("student_id", sa.String(128), nullable=False),
            sa.Column("student_institution_id", sa.String(20), nullable=False),
            sa.Column("bus_device_id", sa.BigInteger(), nullable=False),
            sa.Column("stop_name", sa.String(150), nullable=True),
            sa.Column("pickup_point", sa.String(150), nullable=True),
            sa.Column("card_uid", sa.String(32), nullable=True),
            sa.Column("status", sa.String(16), server_default="active", nullable=False),
            sa.Column("effective_from", sa.Date(), nullable=True),
            sa.Column("effective_to", sa.Date(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
    _add_foreign_key("transport_passengers", "fk_transport_passengers_institution", "institution_id", "institutions", ondelete="CASCADE")
    _add_foreign_key("transport_passengers", "fk_transport_passengers_student", "student_id", "users")
    _add_foreign_key("transport_passengers", "fk_transport_passengers_student_institution", "student_institution_id", "institutions")
    _add_foreign_key("transport_passengers", "fk_transport_passengers_bus_device", "bus_device_id", "bus_devices", ondelete="CASCADE")
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_transport_passengers_active_student "
        "ON transport_passengers (institution_id, student_id) WHERE status = 'active'"
    )
    for name, col in (
        ("ix_transport_passengers_institution_id", "institution_id"),
        ("ix_transport_passengers_student_id", "student_id"),
        ("ix_transport_passengers_student_institution_id", "student_institution_id"),
        ("ix_transport_passengers_bus_device_id", "bus_device_id"),
        ("ix_transport_passengers_card_uid", "card_uid"),
    ):
        if name not in {i["name"] for i in _insp().get_indexes("transport_passengers") if i.get("name")}:
            op.create_index(name, "transport_passengers", [col])

    # Standard 0066 tenant_isolation policy on the NEW table only.
    bind.execute(sa.text("ALTER TABLE transport_passengers ENABLE ROW LEVEL SECURITY"))
    bind.execute(sa.text("ALTER TABLE transport_passengers FORCE ROW LEVEL SECURITY"))
    bind.execute(sa.text("DROP POLICY IF EXISTS tenant_isolation ON transport_passengers"))
    bind.execute(
        sa.text(
            "CREATE POLICY tenant_isolation ON transport_passengers FOR ALL USING ("
            "current_setting('app.current_platform', true) = 'true' "
            "OR institution_id = current_setting('app.current_institution_id', true))"
        )
    )

    if "fee_receipt_allocations" not in tables:
        op.create_table(
            "fee_receipt_allocations",
            sa.Column("id", sa.String(64), nullable=False),
            sa.Column("organization_id", sa.String(64), nullable=False),
            sa.Column("receipt_id", sa.String(40), nullable=False),
            sa.Column("collecting_institution_id", sa.String(64), nullable=False),
            sa.Column("beneficiary_institution_id", sa.String(64), nullable=False),
            sa.Column("student_id", sa.String(128), nullable=True),
            sa.Column("student_institution_id", sa.String(64), nullable=True),
            sa.Column("service_domain", sa.String(32), nullable=False),
            sa.Column("amount", sa.Numeric(12, 2), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
    _add_foreign_key("fee_receipt_allocations", "fk_fee_receipt_allocations_organization", "organization_id", "organizations", ondelete="CASCADE")
    _add_foreign_key("fee_receipt_allocations", "fk_fee_receipt_allocations_receipt", "receipt_id", "fee_receipts")
    _add_foreign_key("fee_receipt_allocations", "fk_fee_receipt_allocations_collecting", "collecting_institution_id", "institutions")
    _add_foreign_key("fee_receipt_allocations", "fk_fee_receipt_allocations_beneficiary", "beneficiary_institution_id", "institutions")
    _add_check("fee_receipt_allocations", "ck_fee_receipt_allocation_positive", "amount > 0")
    _add_check(
        "fee_receipt_allocations", "ck_fee_receipt_allocation_domain",
        "service_domain IN ('tuition', 'hostel', 'transport', 'kitchen', 'stores', 'other')",
    )
    for name, col in (
        ("ix_fee_receipt_allocations_organization_id", "organization_id"),
        ("ix_fee_receipt_allocations_receipt_id", "receipt_id"),
    ):
        if name not in {i["name"] for i in _insp().get_indexes("fee_receipt_allocations") if i.get("name")}:
            op.create_index(name, "fee_receipt_allocations", [col])

    if "org_settlement_transfers" not in tables:
        op.create_table(
            "org_settlement_transfers",
            sa.Column("id", sa.String(64), nullable=False),
            sa.Column("organization_id", sa.String(64), nullable=False),
            sa.Column("from_institution_id", sa.String(64), nullable=False),
            sa.Column("to_institution_id", sa.String(64), nullable=False),
            sa.Column("service_domain", sa.String(32), nullable=False),
            sa.Column("amount", sa.Numeric(12, 2), nullable=False),
            sa.Column("transfer_date", sa.Date(), nullable=False),
            sa.Column("reference_no", sa.String(128), nullable=True),
            sa.Column("notes", sa.String(500), nullable=True),
            sa.Column("recorded_by", sa.String(128), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
    _add_foreign_key("org_settlement_transfers", "fk_org_settlement_transfers_organization", "organization_id", "organizations", ondelete="CASCADE")
    _add_foreign_key("org_settlement_transfers", "fk_org_settlement_transfers_from", "from_institution_id", "institutions")
    _add_foreign_key("org_settlement_transfers", "fk_org_settlement_transfers_to", "to_institution_id", "institutions")
    _add_check("org_settlement_transfers", "ck_org_settlement_transfer_positive", "amount > 0")
    _add_check("org_settlement_transfers", "ck_org_settlement_transfer_distinct", "from_institution_id <> to_institution_id")
    _add_check(
        "org_settlement_transfers", "ck_org_settlement_transfer_domain",
        "service_domain IN ('tuition', 'hostel', 'transport', 'kitchen', 'stores', 'other')",
    )
    if "ix_org_settlement_transfers_organization_id" not in {i["name"] for i in _insp().get_indexes("org_settlement_transfers") if i.get("name")}:
        op.create_index("ix_org_settlement_transfers_organization_id", "org_settlement_transfers", ["organization_id"])

    # -- Cross-wing student origin columns ------------------------------
    for table in ("hostel_allocations", "hostel_members", "mess_attendance"):
        if "student_institution_id" not in _cols(table):
            op.add_column(table, sa.Column("student_institution_id", sa.String(20), nullable=True))
        _add_foreign_key(table, f"fk_{table}_student_institution", "student_institution_id", "institutions")
        if f"ix_{table}_student_institution_id" not in {i["name"] for i in _insp().get_indexes(table) if i.get("name")}:
            op.create_index(f"ix_{table}_student_institution_id", table, ["student_institution_id"])
        bind.execute(
            sa.text(f"UPDATE {table} SET student_institution_id = institution_id "
                    "WHERE student_institution_id IS NULL AND institution_id IS NOT NULL")
        )

    if "beneficiary_institution_id" not in _cols("fee_heads"):
        op.add_column("fee_heads", sa.Column("beneficiary_institution_id", sa.String(64), nullable=True))
    if "service_domain" not in _cols("fee_heads"):
        op.add_column("fee_heads", sa.Column("service_domain", sa.String(32), nullable=True))
    _add_foreign_key("fee_heads", "fk_fee_heads_beneficiary_institution", "beneficiary_institution_id", "institutions")
    _add_check(
        "fee_heads", "ck_fee_heads_service_domain",
        "service_domain IS NULL OR service_domain IN ('tuition', 'hostel', 'transport', 'kitchen', 'stores', 'other')",
    )

    role_exists = bind.execute(
        sa.text("SELECT 1 FROM pg_roles WHERE rolname = :role"), {"role": RUNTIME_ROLE}
    ).scalar()
    if role_exists:
        for table in NEW_TABLES:
            bind.execute(sa.text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {RUNTIME_ROLE}"))


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("DROP POLICY IF EXISTS tenant_isolation ON transport_passengers"))
    for table in reversed(NEW_TABLES):
        if table in _tables():
            op.drop_table(table)
    for table in ("hostel_allocations", "hostel_members", "mess_attendance"):
        if "student_institution_id" in _cols(table):
            op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS fk_{table}_student_institution")
            op.drop_index(f"ix_{table}_student_institution_id", table_name=table, if_exists=True)
            op.drop_column(table, "student_institution_id")
    if "beneficiary_institution_id" in _cols("fee_heads"):
        op.execute("ALTER TABLE fee_heads DROP CONSTRAINT IF EXISTS fk_fee_heads_beneficiary_institution")
        op.drop_column("fee_heads", "beneficiary_institution_id")
    if "service_domain" in _cols("fee_heads"):
        op.execute("ALTER TABLE fee_heads DROP CONSTRAINT IF EXISTS ck_fee_heads_service_domain")
        op.drop_column("fee_heads", "service_domain")
