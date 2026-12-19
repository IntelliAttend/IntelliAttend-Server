"""Student Expenses: wallet ledger, deposits, transactions, paybacks, mess attendance.

Revision ID: qa0104_student_expenses
Revises: qa0103_stores_enhancements
Create Date: 2026-12-11

Creates the student-expenses tables from the models metadata and seeds the
default expense categories per institution. No existing table is altered.
"""

import sqlalchemy as sa

from alembic import op

revision = "qa0104_student_expenses"
down_revision = "qa0103_stores_enhancements"
branch_labels = None
depends_on = None

TABLES = (
    "expense_categories",
    "student_expense_accounts",
    "student_expense_ledger",
    "student_deposits",
    "student_expense_transactions",
    "student_expense_items",
    "student_paybacks",
    "mess_attendance",
    "student_expenses_audit_events",
)

NEW_PERMISSIONS = (
    "student-expenses:view",
    "student-expenses:manage",
    "student-expenses:deposit",
    "student-expenses:payback:approve",
    "student-expenses:attendance",
    "student-expenses:report:view",
    "student-expenses:report:export",
)

PERMISSION_COPY = (
    ("accounts:view", "student-expenses:view"),
    ("accounts:view", "student-expenses:report:view"),
    ("accounts:report:export", "student-expenses:report:export"),
    ("accounts:voucher:create", "student-expenses:manage"),
    ("accounts:voucher:create", "student-expenses:deposit"),
    ("accounts:voucher:create", "student-expenses:attendance"),
    ("accounts:voucher:approve", "student-expenses:payback:approve"),
)

CATEGORIES = (
    # kind, code, name, refundable, sort
    ("DEPOSIT", "HOSTEL_DEPOSIT", "Hostel Deposit", True, 1),
    ("DEPOSIT", "MESS_DEPOSIT", "Mess Deposit", True, 2),
    ("DEPOSIT", "CAUTION_DEPOSIT", "Caution Deposit", True, 3),
    ("DEPOSIT", "SECURITY_DEPOSIT", "Security Deposit", True, 4),
    ("DEPOSIT", "OTHER", "Other Deposit", False, 5),
    ("CAFETERIA", "GENERAL", "General", False, 1),
    ("CAFETERIA", "FOOD", "Food", False, 2),
    ("CAFETERIA", "BEVERAGE", "Beverage", False, 3),
    ("HOSTEL", "HOSTEL_CHARGES", "Hostel Charges", False, 1),
    ("HOSTEL", "ACCOMMODATION", "Accommodation Charges", False, 2),
    ("HOSTEL", "LAUNDRY", "Laundry Charges", False, 3),
    ("HOSTEL", "MAINTENANCE", "Maintenance Charges", False, 4),
    ("HOSTEL", "OTHER", "Other Hostel Expenses", False, 5),
    ("MESS", "BREAKFAST", "Breakfast", False, 1),
    ("MESS", "LUNCH", "Lunch", False, 2),
    ("MESS", "EVENING_SNACKS", "Evening Snacks", False, 3),
    ("MESS", "DINNER", "Dinner", False, 4),
    ("MESS", "SPECIAL", "Special Meals", False, 5),
    ("PAYBACK", "DEPOSIT_REFUND", "Deposit Refund", False, 1),
    ("PAYBACK", "OVERPAYMENT_REFUND", "Overpayment Refund", False, 2),
    ("PAYBACK", "OTHER", "Other Refund", False, 3),
)


def _tables():
    from app.models.base import Base

    import app.models.student_expenses  # noqa: F401

    return [Base.metadata.tables[name] for name in TABLES if name in Base.metadata.tables]


def upgrade() -> None:
    bind = op.get_bind()
    for table in _tables():
        table.create(bind=bind, checkfirst=True)

    bind.execute(
        sa.text(
            """
            INSERT INTO institution_modules
                (institution_id, module_code, enabled, plan_code, config, activated_at)
            SELECT institution_id, 'student_expenses', true, plan_code, '{}'::jsonb, now()
            FROM institution_modules
            WHERE module_code IN ('accounts', 'hostel_seats', 'kitchen_inventory')
            ON CONFLICT (institution_id, module_code) DO NOTHING
            """
        )
    )
    for kind, code, name, refundable, sort_order in CATEGORIES:
        bind.execute(
            sa.text(
                """
                INSERT INTO expense_categories
                    (id, institution_id, kind, code, name, is_refundable, is_active, sort_order, created_at, updated_at)
                SELECT md5(id || :seed_key), id, :kind, :code, :name, :refundable, true, :sort_order, now(), now()
                FROM institutions
                ON CONFLICT (institution_id, kind, code) DO NOTHING
                """
            ),
            {
                "seed_key": f":{kind}:{code}",
                "kind": kind,
                "code": code,
                "name": name,
                "refundable": refundable,
                "sort_order": sort_order,
            },
        )
    _copy_custom_role_permissions()


def _copy_custom_role_permissions() -> None:
    bind = op.get_bind()
    for old_permission, new_permission in PERMISSION_COPY:
        bind.execute(
            sa.text(
                """
                INSERT INTO institution_role_permissions
                    (institution_id, role_key, permission, allowed, updated_at)
                SELECT source.institution_id, source.role_key, CAST(:new_permission AS varchar),
                       true, now()
                FROM institution_role_permissions AS source
                WHERE source.permission = :old_permission
                  AND source.allowed = true
                  AND NOT EXISTS (
                      SELECT 1 FROM institution_role_permissions AS existing
                      WHERE existing.institution_id = source.institution_id
                        AND existing.role_key = source.role_key
                        AND existing.permission = CAST(:new_permission AS varchar)
                  )
                ON CONFLICT (institution_id, role_key, permission) DO NOTHING
                """
            ),
            {"old_permission": old_permission, "new_permission": new_permission},
        )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "DELETE FROM institution_role_permissions WHERE permission IN :permissions"
        ).bindparams(sa.bindparam("permissions", expanding=True)),
        {"permissions": NEW_PERMISSIONS},
    )
    bind.execute(sa.text("DELETE FROM institution_modules WHERE module_code = 'student_expenses'"))
    for table in reversed(_tables()):
        table.drop(bind=bind, checkfirst=True)
