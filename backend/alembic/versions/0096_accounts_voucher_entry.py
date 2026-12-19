"""Voucher entry: configurable numbering, party/payment fields and master data.

Revision ID: qa0096_accounts_voucher_entry
Revises: qa0095_accounts_personas
Create Date: 2026-12-05

The voucher entry screen stores business fields on the existing voucher row
(party name, idempotency key, editor) and keeps money movement in the existing
double-entry tables. Only configuration columns and seed master data are added;
no parallel accounting tables are introduced.
"""

import uuid
from datetime import date, timedelta

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "qa0096_accounts_voucher_entry"
down_revision = "qa0095_accounts_personas"
branch_labels = None
depends_on = None

DEFAULT_PAYMENT_MODES = [
    "CASH",
    "BANK_TRANSFER",
    "CHEQUE",
    "UPI",
    "NEFT",
    "RTGS",
    "OTHER",
]

# (code, name) — configurable rows, never hard-coded in the UI.
EXPENSE_HEADS = (
    ("EXP-STUDENT", "Student Expenses"),
    ("EXP-CONSTRUCTION", "Construction Expenses"),
    ("EXP-AUTO", "Auto Charges"),
    ("EXP-KNAGAR", "K.Nagar.Branch"),
    ("EXP-TRADERS", "Traders"),
    ("EXP-PARCELS", "Parcels"),
    ("EXP-TEACH-SAL", "Teaching Salaries KN"),
    ("EXP-NONTEACH-SAL", "NonTeaching Salaries KN"),
    ("EXP-DRIVER-SAL", "Driver & Cleaners Salaries KN"),
)


def _tenant() -> sa.Column:
    return sa.Column("institution_id", sa.String(20), nullable=False)


def upgrade() -> None:
    # Artifacts previously stored only the MIME type, so the UI could not show
    # the uploaded document's name. Nullable and additive for every module.
    op.add_column(
        "artifacts", sa.Column("original_name", sa.String(255), nullable=True)
    )

    op.add_column("vouchers", sa.Column("party_name", sa.String(150), nullable=True))
    op.add_column("vouchers", sa.Column("idempotency_key", sa.String(80), nullable=True))
    op.add_column("vouchers", sa.Column("updated_by", sa.String(128), nullable=True))
    op.create_index(
        "uq_vouchers_scope_idempotency",
        "vouchers",
        ["institution_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.create_index(
        "ix_vouchers_scope_party_date", "vouchers", ["institution_id", "party_name", "voucher_date"]
    )

    op.add_column(
        "accounts_settings",
        sa.Column(
            "voucher_number_format",
            sa.String(80),
            nullable=False,
            server_default="{PREFIX}-{SEQ:5}",
        ),
    )
    op.add_column(
        "accounts_settings",
        sa.Column(
            "payment_modes",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text(
                "'[\"CASH\",\"BANK_TRANSFER\",\"CHEQUE\",\"UPI\",\"NEFT\",\"RTGS\",\"OTHER\"]'::jsonb"
            ),
        ),
    )
    op.add_column(
        "accounts_settings",
        sa.Column("allow_past_dates", sa.Boolean, nullable=False, server_default=sa.text("true")),
    )
    op.add_column(
        "accounts_settings",
        sa.Column("past_date_limit_days", sa.Integer, nullable=False, server_default="365"),
    )

    _seed_master_data()


def _seed_master_data() -> None:
    """Seed configurable heads/accounts/settings for every existing tenant.

    Inserts are idempotent so a re-run against a partially seeded database is
    safe. RLS is forced on the accounts tables; each tenant's rows are written
    with the matching session variable set.
    """
    bind = op.get_bind()
    tenants = bind.execute(sa.text("SELECT id FROM institutions ORDER BY id")).scalars().all()
    today = date.today()

    for tenant_id in tenants:
        bind.execute(
            sa.text("SELECT set_config('app.current_institution_id', :tid, true)"),
            {"tid": tenant_id},
        )

        settings = bind.execute(
            sa.text(
                "SELECT financial_year_start_month FROM accounts_settings "
                "WHERE institution_id = :tid"
            ),
            {"tid": tenant_id},
        ).scalar_one_or_none()
        start_month = int(settings or 4)

        # Cash and bank control accounts.
        cash_head = _ensure_head(
            bind, tenant_id, "ASSET-CASH", "Cash in Hand", "ASSET", "DEBIT"
        )
        bank_head = _ensure_head(
            bind, tenant_id, "ASSET-BANK", "Bank Accounts", "ASSET", "DEBIT"
        )
        cash_account = _ensure_account(
            bind, tenant_id, cash_head, "CASH-001", "Cash in Hand", "CASH", None
        )
        bank_account = _ensure_account(
            bind, tenant_id, bank_head, "BANK-001", "Main Bank Account", "BANK", "Main Bank"
        )

        # Sample expense heads from the reference screen, each with its own
        # posting ledger. Administrators can rename/add more from the UI.
        for code, name in EXPENSE_HEADS:
            head_id = _ensure_head(bind, tenant_id, code, name, "EXPENSE", "DEBIT")
            _ensure_account(
                bind,
                tenant_id,
                head_id,
                code.replace("EXP-", "ACC-"),
                name,
                "GENERAL",
                None,
            )

        # Current financial year from the configured start month.
        if today.month >= start_month:
            fy_start_year = today.year
        else:
            fy_start_year = today.year - 1
        fy_start = date(fy_start_year, start_month, 1)
        if start_month == 1:
            fy_end = date(fy_start_year, 12, 31)
        else:
            fy_end = date(fy_start_year + 1, start_month, 1) - timedelta(days=1)
        fy_code = f"FY{fy_start.year}-{str(fy_end.year)[-2:]}"
        bind.execute(
            sa.text(
                """
                INSERT INTO financial_years
                    (id, institution_id, code, name, starts_on, ends_on, is_active)
                VALUES
                    (:id, :tid, :code, :name, :starts_on, :ends_on, true)
                ON CONFLICT (institution_id, code) DO NOTHING
                """
            ),
            {
                "id": str(uuid.uuid4()),
                "tid": tenant_id,
                "code": fy_code,
                "name": f"Financial Year {fy_start.year}-{str(fy_end.year)[-2:]}",
                "starts_on": fy_start,
                "ends_on": fy_end,
            },
        )

        bind.execute(
            sa.text(
                """
                INSERT INTO accounts_settings
                    (institution_id, financial_year_start_month, base_currency,
                     dual_approval_ceiling, default_cash_account_id,
                     default_bank_account_id, voucher_number_format,
                     payment_modes, allow_past_dates, past_date_limit_days)
                VALUES
                    (:tid, :start_month, 'INR', 0, :cash, :bank,
                     '{PREFIX}-{SEQ:5}', CAST(:modes AS jsonb), true, 365)
                ON CONFLICT (institution_id) DO NOTHING
                """
            ),
            {
                "tid": tenant_id,
                "start_month": start_month,
                "cash": cash_account,
                "bank": bank_account,
                "modes": _json_literal(DEFAULT_PAYMENT_MODES),
            },
        )
        # Older settings rows have no defaults yet.
        bind.execute(
            sa.text(
                """
                UPDATE accounts_settings
                SET default_cash_account_id = COALESCE(default_cash_account_id, :cash),
                    default_bank_account_id = COALESCE(default_bank_account_id, :bank)
                WHERE institution_id = :tid
                """
            ),
            {"tid": tenant_id, "cash": cash_account, "bank": bank_account},
        )


def _json_literal(values: list[str]) -> str:
    return "[" + ",".join(f'"{value}"' for value in values) + "]"


def _ensure_head(
    bind, tenant_id: str, code: str, name: str, category: str, nature: str
) -> str:
    row = bind.execute(
        sa.text(
            "SELECT id FROM account_heads WHERE institution_id = :tid AND code = :code"
        ),
        {"tid": tenant_id, "code": code},
    ).scalar_one_or_none()
    if row:
        return row
    head_id = str(uuid.uuid4())
    bind.execute(
        sa.text(
            """
            INSERT INTO account_heads
                (id, institution_id, code, name, category, parent_id, nature,
                 is_active, created_at, updated_at)
            VALUES
                (:id, :tid, :code, :name, :category, NULL, :nature, true, now(), now())
            """
        ),
        {
            "id": head_id,
            "tid": tenant_id,
            "code": code,
            "name": name,
            "category": category,
            "nature": nature,
        },
    )
    return head_id


def _ensure_account(
    bind,
    tenant_id: str,
    head_id: str,
    code: str,
    name: str,
    account_type: str,
    bank_name: str | None,
) -> str:
    row = bind.execute(
        sa.text(
            "SELECT id FROM accounts WHERE institution_id = :tid AND code = :code"
        ),
        {"tid": tenant_id, "code": code},
    ).scalar_one_or_none()
    if row:
        return row
    account_id = str(uuid.uuid4())
    bind.execute(
        sa.text(
            """
            INSERT INTO accounts
                (id, institution_id, head_id, code, name, account_type, bank_name,
                 opening_balance, opening_nature, is_active, created_at, updated_at)
            VALUES
                (:id, :tid, :head_id, :code, :name, :account_type, :bank_name,
                 0, 'DEBIT', true, now(), now())
            """
        ),
        {
            "id": account_id,
            "tid": tenant_id,
            "head_id": head_id,
            "code": code,
            "name": name,
            "account_type": account_type,
            "bank_name": bank_name,
        },
    )
    return account_id


def downgrade() -> None:
    op.drop_column("artifacts", "original_name")
    op.drop_index("ix_vouchers_scope_party_date", table_name="vouchers")
    op.drop_index("uq_vouchers_scope_idempotency", table_name="vouchers")
    op.drop_column("vouchers", "updated_by")
    op.drop_column("vouchers", "idempotency_key")
    op.drop_column("vouchers", "party_name")

    op.drop_column("accounts_settings", "past_date_limit_days")
    op.drop_column("accounts_settings", "allow_past_dates")
    op.drop_column("accounts_settings", "payment_modes")
    op.drop_column("accounts_settings", "voucher_number_format")
