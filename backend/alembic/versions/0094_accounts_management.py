"""Accounts management: chart of accounts, vouchers, ledger, cheques, fuel.

Revision ID: qa0094_accounts_management
Revises: qa0093_merge_hostel_store
Create Date: 2026-12-04

All money is Numeric(18,2). Ledger and cheque events are append-only.
"""

import sqlalchemy as sa

from alembic import op

revision = "qa0094_accounts_management"
down_revision = "qa0093_merge_hostel_store"
branch_labels = None
depends_on = None

TABLES = (
    "accounts_settings",
    "financial_years",
    "voucher_sequences",
    "account_heads",
    "accounts",
    "account_openings",
    "vouchers",
    "voucher_lines",
    "ledger_entries",
    "vehicles",
    "vehicle_expenses",
    "fuel_entries",
    "cheques",
    "cheque_events",
    "accounts_audit_events",
    "accounts_notification_settings",
    "accounts_notification_history",
)


def _rls(table: str, action: str = "create") -> None:
    if action == "create":
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"""
            DO $$
            BEGIN
              IF NOT EXISTS (
                SELECT 1 FROM pg_policy
                WHERE polrelid = 'public.{table}'::regclass AND polname = 'tenant_isolation'
              ) THEN
                CREATE POLICY tenant_isolation ON public.{table} FOR ALL
                USING (institution_id = current_setting('app.current_institution_id', true)::text)
                WITH CHECK (institution_id = current_setting('app.current_institution_id', true)::text);
              END IF;
            END $$;
            """
        )
    else:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON public.{table}")


def _tenant() -> sa.Column:
    return sa.Column(
        "institution_id",
        sa.String(20),
        sa.ForeignKey("institutions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )


def _created() -> sa.Column:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
    )


def _updated() -> sa.Column:
    return sa.Column(
        "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
    )


def upgrade() -> None:
    op.create_table(
        "accounts_settings",
        _tenant(),
        sa.Column("financial_year_start_month", sa.Integer, nullable=False, server_default="4"),
        sa.Column("base_currency", sa.String(10), nullable=False, server_default="INR"),
        sa.Column("dual_approval_ceiling", sa.Numeric(18, 2), nullable=False, server_default="0"),
        sa.Column("default_cash_account_id", sa.String(36), nullable=True),
        sa.Column("default_bank_account_id", sa.String(36), nullable=True),
        sa.Column("updated_by", sa.String(128), nullable=True),
        _created(),
        _updated(),
        sa.PrimaryKeyConstraint("institution_id"),
        sa.CheckConstraint(
            "financial_year_start_month BETWEEN 1 AND 12", name="ck_accounts_settings_fy_month"
        ),
    )

    op.create_table(
        "financial_years",
        sa.Column("id", sa.String(36), primary_key=True),
        _tenant(),
        sa.Column("code", sa.String(20), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("starts_on", sa.Date(), nullable=False),
        sa.Column("ends_on", sa.Date(), nullable=False),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("true")),
        _created(),
        sa.UniqueConstraint("institution_id", "code", name="uq_financial_years_scope_code"),
        sa.CheckConstraint("ends_on > starts_on", name="ck_financial_years_range"),
    )

    op.create_table(
        "voucher_sequences",
        sa.Column("id", sa.String(36), primary_key=True),
        _tenant(),
        sa.Column("financial_year_id", sa.String(36), nullable=True),
        sa.Column("voucher_type", sa.String(30), nullable=False),
        sa.Column("prefix", sa.String(20), nullable=False),
        sa.Column("last_number", sa.Integer, nullable=False, server_default="0"),
        _updated(),
        sa.UniqueConstraint(
            "institution_id", "financial_year_id", "voucher_type",
            name="uq_voucher_sequences_scope_type",
        ),
    )

    op.create_table(
        "account_heads",
        sa.Column("id", sa.String(36), primary_key=True),
        _tenant(),
        sa.Column("code", sa.String(40), nullable=False),
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("category", sa.String(20), nullable=False),
        sa.Column("parent_id", sa.String(36), sa.ForeignKey("account_heads.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("nature", sa.String(10), nullable=False, server_default="DEBIT"),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("true")),
        _created(),
        _updated(),
        sa.UniqueConstraint("institution_id", "code", name="uq_account_heads_scope_code"),
        sa.CheckConstraint(
            "category IN ('ASSET','LIABILITY','INCOME','EXPENSE','CAPITAL')",
            name="ck_account_heads_category",
        ),
        sa.CheckConstraint("nature IN ('DEBIT','CREDIT')", name="ck_account_heads_nature"),
    )
    op.create_index("ix_account_heads_scope", "account_heads", ["institution_id", "category"])

    op.create_table(
        "accounts",
        sa.Column("id", sa.String(36), primary_key=True),
        _tenant(),
        sa.Column("head_id", sa.String(36), sa.ForeignKey("account_heads.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("code", sa.String(50), nullable=False),
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("account_type", sa.String(20), nullable=False, server_default="GENERAL"),
        sa.Column("bank_name", sa.String(150), nullable=True),
        sa.Column("bank_account_number", sa.String(60), nullable=True),
        sa.Column("branch", sa.String(100), nullable=True),
        sa.Column("ifsc", sa.String(30), nullable=True),
        sa.Column("opening_balance", sa.Numeric(18, 2), nullable=False, server_default="0"),
        sa.Column("opening_nature", sa.String(10), nullable=False, server_default="DEBIT"),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("true")),
        _created(),
        _updated(),
        sa.UniqueConstraint("institution_id", "code", name="uq_accounts_scope_code"),
        sa.CheckConstraint(
            "account_type IN ('CASH','BANK','RECEIVABLE','PAYABLE','GENERAL')", name="ck_accounts_type"
        ),
        sa.CheckConstraint("opening_nature IN ('DEBIT','CREDIT')", name="ck_accounts_opening_nature"),
    )
    op.create_index("ix_accounts_scope_head", "accounts", ["institution_id", "head_id"])

    op.create_table(
        "account_openings",
        sa.Column("id", sa.String(36), primary_key=True),
        _tenant(),
        sa.Column("account_id", sa.String(36), sa.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("financial_year_id", sa.String(36), nullable=True),
        sa.Column("campus_id", sa.String(50), nullable=True),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False, server_default="0"),
        sa.Column("nature", sa.String(10), nullable=False, server_default="DEBIT"),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("created_by", sa.String(128), nullable=True),
        _created(),
        sa.CheckConstraint("nature IN ('DEBIT','CREDIT')", name="ck_account_openings_nature"),
    )

    op.create_table(
        "vouchers",
        sa.Column("id", sa.String(36), primary_key=True),
        _tenant(),
        sa.Column("financial_year_id", sa.String(36), nullable=True),
        sa.Column("voucher_no", sa.String(60), nullable=False),
        sa.Column("voucher_date", sa.Date(), nullable=False),
        sa.Column("voucher_type", sa.String(30), nullable=False),
        sa.Column("source_domain", sa.String(30), nullable=False, server_default="ACCOUNTS"),
        sa.Column("campus_id", sa.String(50), nullable=True),
        sa.Column("payment_mode", sa.String(20), nullable=False, server_default="CASH"),
        sa.Column("reference_no", sa.String(100), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("total_debit", sa.Numeric(18, 2), nullable=False, server_default="0"),
        sa.Column("total_credit", sa.Numeric(18, 2), nullable=False, server_default="0"),
        sa.Column("status", sa.String(20), nullable=False, server_default="DRAFT"),
        sa.Column("created_by", sa.String(128), nullable=True),
        sa.Column("approved_by", sa.String(128), nullable=True),
        sa.Column("posted_by", sa.String(128), nullable=True),
        sa.Column("cancelled_by", sa.String(128), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancellation_reason", sa.Text(), nullable=True),
        _created(),
        _updated(),
        sa.UniqueConstraint("institution_id", "voucher_no", name="uq_vouchers_scope_number"),
        sa.CheckConstraint(
            "voucher_type IN ('PAYMENT','RECEIPT','CONTRA','JOURNAL','DEBIT_NOTE','CREDIT_NOTE')",
            name="ck_vouchers_type",
        ),
        sa.CheckConstraint(
            "status IN ('DRAFT','PENDING_APPROVAL','APPROVED','POSTED','CANCELLED')",
            name="ck_vouchers_status",
        ),
    )
    op.create_index("ix_vouchers_scope_date_type", "vouchers", ["institution_id", "voucher_date", "voucher_type"])

    op.create_table(
        "voucher_lines",
        sa.Column("id", sa.String(36), primary_key=True),
        _tenant(),
        sa.Column("voucher_id", sa.String(36), sa.ForeignKey("vouchers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("account_id", sa.String(36), sa.ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("head_id", sa.String(36), sa.ForeignKey("account_heads.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("debit", sa.Numeric(18, 2), nullable=False, server_default="0"),
        sa.Column("credit", sa.Numeric(18, 2), nullable=False, server_default="0"),
        sa.Column("narration", sa.Text(), nullable=True),
        sa.Column("line_order", sa.Integer, nullable=False, server_default="1"),
        sa.CheckConstraint("debit >= 0 AND credit >= 0", name="ck_voucher_lines_non_negative"),
        sa.CheckConstraint("NOT (debit > 0 AND credit > 0)", name="ck_voucher_lines_one_side"),
    )
    op.create_index("ix_voucher_lines_voucher", "voucher_lines", ["voucher_id"])

    op.create_table(
        "ledger_entries",
        sa.Column("id", sa.String(36), primary_key=True),
        _tenant(),
        sa.Column("voucher_id", sa.String(36), sa.ForeignKey("vouchers.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("account_id", sa.String(36), sa.ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("head_id", sa.String(36), sa.ForeignKey("account_heads.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("entry_date", sa.Date(), nullable=False),
        sa.Column("value_date", sa.Date(), nullable=True),
        sa.Column("debit", sa.Numeric(18, 2), nullable=False, server_default="0"),
        sa.Column("credit", sa.Numeric(18, 2), nullable=False, server_default="0"),
        sa.Column("balance_after", sa.Numeric(18, 2), nullable=False, server_default="0"),
        sa.Column("source_domain", sa.String(30), nullable=False, server_default="ACCOUNTS"),
        sa.Column("reference_no", sa.String(100), nullable=True),
        sa.Column("narration", sa.Text(), nullable=True),
        sa.Column("actor_id", sa.String(128), nullable=True),
        sa.Column("reversal_of", sa.String(36), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("debit >= 0 AND credit >= 0", name="ck_ledger_entries_non_negative"),
        sa.CheckConstraint("NOT (debit > 0 AND credit > 0)", name="ck_ledger_entries_one_side"),
    )
    op.create_index("ix_ledger_scope_account_date", "ledger_entries", ["institution_id", "account_id", "entry_date"])

    op.create_table(
        "vehicles",
        sa.Column("id", sa.String(36), primary_key=True),
        _tenant(),
        sa.Column("vehicle_number", sa.String(40), nullable=False),
        sa.Column("vehicle_name", sa.String(150), nullable=False),
        sa.Column("driver_name", sa.String(150), nullable=True),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("true")),
        _created(),
        sa.UniqueConstraint("institution_id", "vehicle_number", name="uq_vehicles_scope_number"),
    )

    op.create_table(
        "vehicle_expenses",
        sa.Column("id", sa.String(36), primary_key=True),
        _tenant(),
        sa.Column("vehicle_id", sa.String(36), sa.ForeignKey("vehicles.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("expense_date", sa.Date(), nullable=False),
        sa.Column("driver_name", sa.String(150), nullable=True),
        sa.Column("category", sa.String(30), nullable=False),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("payment_mode", sa.String(20), nullable=False, server_default="CASH"),
        sa.Column("receipt_artifact_id", sa.String(36), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="PENDING"),
        sa.Column("voucher_id", sa.String(36), nullable=True),
        sa.Column("created_by", sa.String(128), nullable=True),
        sa.Column("approved_by", sa.String(128), nullable=True),
        _created(),
        sa.CheckConstraint(
            "category IN ('FUEL','MAINTENANCE','REPAIRS','INSURANCE','VEHICLE_TAX','OTHER')",
            name="ck_vehicle_expenses_category",
        ),
    )
    op.create_index("ix_vehicle_expenses_scope_date", "vehicle_expenses", ["institution_id", "expense_date"])

    op.create_table(
        "fuel_entries",
        sa.Column("id", sa.String(36), primary_key=True),
        _tenant(),
        sa.Column("entry_no", sa.String(60), nullable=False),
        sa.Column("entry_date", sa.Date(), nullable=False),
        sa.Column("vehicle_id", sa.String(36), sa.ForeignKey("vehicles.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("fuel_type", sa.String(30), nullable=False),
        sa.Column("fuel_station", sa.String(150), nullable=False),
        sa.Column("quantity_litres", sa.Numeric(18, 2), nullable=False),
        sa.Column("rate_per_litre", sa.Numeric(18, 2), nullable=False),
        sa.Column("total_amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("odometer_reading", sa.Integer, nullable=True),
        sa.Column("driver_name", sa.String(150), nullable=True),
        sa.Column("payment_mode", sa.String(20), nullable=False, server_default="CASH"),
        sa.Column("bill_artifact_id", sa.String(36), nullable=True),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="PENDING"),
        sa.Column("voucher_id", sa.String(36), nullable=True),
        sa.Column("created_by", sa.String(128), nullable=True),
        sa.Column("approved_by", sa.String(128), nullable=True),
        _created(),
        sa.UniqueConstraint("institution_id", "entry_no", name="uq_fuel_entries_scope_no"),
        sa.CheckConstraint("quantity_litres > 0 AND rate_per_litre >= 0", name="ck_fuel_positive"),
    )
    op.create_index("ix_fuel_scope_vehicle_date", "fuel_entries", ["institution_id", "vehicle_id", "entry_date"])

    op.create_table(
        "cheques",
        sa.Column("id", sa.String(36), primary_key=True),
        _tenant(),
        sa.Column("cheque_no", sa.String(60), nullable=False),
        sa.Column("bank_name", sa.String(150), nullable=False),
        sa.Column("account_name", sa.String(150), nullable=True),
        sa.Column("account_id", sa.String(36), nullable=True),
        sa.Column("cheque_date", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("party_name", sa.String(150), nullable=True),
        sa.Column("status", sa.String(30), nullable=False, server_default="TO_BE_CLEARED"),
        sa.Column("deposit_date", sa.Date(), nullable=True),
        sa.Column("clearance_date", sa.Date(), nullable=True),
        sa.Column("transaction_reference", sa.String(120), nullable=True),
        sa.Column("reconciliation_details", sa.Text(), nullable=True),
        sa.Column("voucher_id", sa.String(36), nullable=True),
        sa.Column("created_by", sa.String(128), nullable=True),
        _created(),
        _updated(),
        sa.UniqueConstraint("institution_id", "cheque_no", name="uq_cheques_scope_no"),
        sa.CheckConstraint(
            "status IN ('TO_BE_CLEARED','SENT_FOR_CLEARANCE','CLEARED','BOUNCED','CANCELLED')",
            name="ck_cheques_status",
        ),
    )

    op.create_table(
        "cheque_events",
        sa.Column("id", sa.String(36), primary_key=True),
        _tenant(),
        sa.Column("cheque_id", sa.String(36), sa.ForeignKey("cheques.id", ondelete="CASCADE"), nullable=False),
        sa.Column("from_status", sa.String(30), nullable=True),
        sa.Column("to_status", sa.String(30), nullable=False),
        sa.Column("actor_id", sa.String(128), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_cheque_events_cheque", "cheque_events", ["cheque_id"])

    op.create_table(
        "accounts_audit_events",
        sa.Column("id", sa.String(36), primary_key=True),
        _tenant(),
        sa.Column("entity_type", sa.String(50), nullable=False),
        sa.Column("entity_id", sa.String(36), nullable=False),
        sa.Column("action", sa.String(60), nullable=False),
        sa.Column("actor_id", sa.String(128), nullable=True),
        sa.Column("before_state", sa.Text(), nullable=True),
        sa.Column("after_state", sa.Text(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        _created(),
    )
    op.create_index("ix_accounts_audit_entity", "accounts_audit_events", ["institution_id", "entity_type", "entity_id"])

    op.create_table(
        "accounts_notification_settings",
        sa.Column("id", sa.String(36), primary_key=True),
        _tenant(),
        sa.Column("event_key", sa.String(60), nullable=False),
        sa.Column("is_enabled", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.Column("recipients", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("template", sa.Text(), nullable=True),
        sa.Column("updated_by", sa.String(128), nullable=True),
        _updated(),
        sa.UniqueConstraint("institution_id", "event_key", name="uq_accounts_notification_scope_event"),
    )

    op.create_table(
        "accounts_notification_history",
        sa.Column("id", sa.String(36), primary_key=True),
        _tenant(),
        sa.Column("event_key", sa.String(60), nullable=False),
        sa.Column("recipient", sa.String(255), nullable=False),
        sa.Column("entity_type", sa.String(50), nullable=True),
        sa.Column("entity_id", sa.String(36), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="PENDING"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        _created(),
    )

    for table in TABLES:
        _rls(table)


def downgrade() -> None:
    for table in reversed(TABLES):
        _rls(table, "drop")
        op.drop_table(table)
