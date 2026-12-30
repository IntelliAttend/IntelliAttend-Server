"""Capability registry — what a role may do inside one institution.

Capabilities, not role names (P7, CONTEXT.md rule 7): routes and UI gate on
`attendance.mark`, never on `role == "faculty"`. A role is a named bundle of
capabilities, seeded from a template and overridden per user.

Templates are seed presets, not code paths: `solo_operator` (one person does
everything), `departmental` (typical college), `committee` (office split).
The DB stores only per-user overrides; granting here changes what a login
sees via `me/context` without any deployment.

.. note::

   **This vocabulary is on its way out.** It duplicated the RBAC
   `Permission` enum with a coarser alias for each one, and — because no
   route ever checked a capability — the two drifted: `admissions.verify`
   and `office.workflow` were mapped to a module named ``office`` that is
   not a module at all, so they were unreachable under any configuration.

   `Permission` is now the single enforcement vocabulary, and
   `PERMISSION_MODULE` in `app.core.rbac.permissions` is the single module
   mapping. This module keeps the alias table so the platform console and
   the older clients can still speak the coarse vocabulary, and so the
   mapping is not lost in the rename.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from app.core.rbac.permissions import PERMISSION_MODULE, Permission


class Capability(StrEnum):
    ATTENDANCE_MARK = "attendance.mark"
    ATTENDANCE_VIEW = "attendance.view"
    TIMETABLE_VIEW = "timetable.view"
    TIMETABLE_PUBLISH = "timetable.publish"
    SESSION_CREATE = "session.create"
    REPORT_VIEW = "report.view"
    REPORT_EXPORT = "report.export"
    STUDENT_VIEW = "student.view"
    FACULTY_VIEW = "faculty.view"
    BOARD_DISPLAY = "board.display"
    BOARD_UPDATE = "board.update"
    EXAMS_SCHEDULE = "exams.schedule"
    EXAMS_VIEW = "exams.view"
    FEES_VIEW = "fees.view"
    FEES_RECONCILE = "fees.reconcile"
    ADMISSIONS_VERIFY = "admissions.verify"
    OFFICE_WORKFLOW = "office.workflow"
    NOTIFY_SEND = "notify.send"
    LEAVE_APPROVE = "leave.approve"
    SETTINGS_EDIT = "settings.edit"
    USER_MANAGE = "user.manage"
    ACCESS_ASSIGN = "access.assign"
    KITCHEN_VIEW = "kitchen.view"
    KITCHEN_MEMBER_MANAGE = "kitchen.member.manage"
    KITCHEN_MENU_MANAGE = "kitchen.menu.manage"
    KITCHEN_RECIPE_MANAGE = "kitchen.recipe.manage"
    KITCHEN_INGREDIENT_MANAGE = "kitchen.ingredient.manage"
    KITCHEN_STOCK_VIEW = "kitchen.stock.view"
    KITCHEN_STOCK_POST = "kitchen.stock.post"
    KITCHEN_PLAN_MANAGE = "kitchen.plan.manage"
    KITCHEN_PLAN_APPROVE = "kitchen.plan.approve"
    KITCHEN_PURCHASE_MANAGE = "kitchen.purchase.manage"
    KITCHEN_PURCHASE_APPROVE = "kitchen.purchase.approve"
    KITCHEN_ISSUE_POST = "kitchen.issue.post"
    KITCHEN_CONSUMPTION_POST = "kitchen.consumption.post"
    KITCHEN_WASTAGE_POST = "kitchen.wastage.post"
    KITCHEN_REPORT_VIEW = "kitchen.report.view"
    KITCHEN_REPORT_EXPORT = "kitchen.report.export"
    KITCHEN_AUDIT_VIEW = "kitchen.audit.view"
    HOSTEL_VIEW = "hostel.view"
    HOSTEL_SEAT_MANAGE = "hostel.seat.manage"
    HOSTEL_ALLOCATE = "hostel.allocate"
    HOSTEL_REPORT_VIEW = "hostel.report.view"
    HOSTEL_PLAN_VIEW = "hostel.plan.view"
    HOSTEL_PLAN_MANAGE = "hostel.plan.manage"
    HOSTEL_PLAN_PURCHASE = "hostel.plan.purchase"
    HOSTEL_PLAN_REPORT_VIEW = "hostel.plan.report.view"
    HOSTEL_GUEST_MANAGE = "hostel.guest.manage"
    HOSTEL_BED_AVAILABILITY_VIEW = "hostel.bed.view"
    HOSTEL_BED_AVAILABILITY_APPROVE = "hostel.bed.approve"
    ACCOUNTS_VIEW = "accounts.view"
    ACCOUNTS_DASHBOARD_VIEW = "accounts.dashboard.view"
    ACCOUNTS_VOUCHER_CREATE = "accounts.voucher.create"
    ACCOUNTS_VOUCHER_EDIT = "accounts.voucher.edit"
    ACCOUNTS_VOUCHER_APPROVE = "accounts.voucher.approve"
    ACCOUNTS_VOUCHER_CANCEL = "accounts.voucher.cancel"
    ACCOUNTS_LEDGER_MANAGE = "accounts.ledger.manage"
    ACCOUNTS_VEHICLE_EXPENSE_MANAGE = "accounts.vehicle-expense.manage"
    ACCOUNTS_VEHICLE_EXPENSE_APPROVE = "accounts.vehicle-expense.approve"
    ACCOUNTS_VEHICLE_EXPENSE_VIEW = "accounts.vehicle-expense.view"
    ACCOUNTS_VEHICLE_EXPENSE_CREATE = "accounts.vehicle-expense.create"
    ACCOUNTS_VEHICLE_EXPENSE_EDIT = "accounts.vehicle-expense.edit"
    ACCOUNTS_VEHICLE_EXPENSE_CANCEL = "accounts.vehicle-expense.cancel"
    ACCOUNTS_VEHICLE_EXPENSE_PRINT = "accounts.vehicle-expense.print"
    ACCOUNTS_VEHICLE_EXPENSE_EXPORT = "accounts.vehicle-expense.export"
    ACCOUNTS_FUEL_MANAGE = "accounts.fuel.manage"
    ACCOUNTS_FUEL_APPROVE = "accounts.fuel.approve"
    ACCOUNTS_FUEL_VIEW = "accounts.fuel.view"
    ACCOUNTS_FUEL_CREATE = "accounts.fuel.create"
    ACCOUNTS_FUEL_EDIT = "accounts.fuel.edit"
    ACCOUNTS_FUEL_CANCEL = "accounts.fuel.cancel"
    ACCOUNTS_FUEL_PRINT = "accounts.fuel.print"
    ACCOUNTS_FUEL_EXPORT = "accounts.fuel.export"
    ACCOUNTS_CHEQUE_RECONCILE = "accounts.cheque.reconcile"
    ACCOUNTS_CHEQUE_VIEW = "accounts.cheque.view"
    ACCOUNTS_CHEQUE_SUBMIT = "accounts.cheque.submit"
    ACCOUNTS_CHEQUE_EXPORT = "accounts.cheque.export"
    ACCOUNTS_CHEQUE_CLEAR = "accounts.cheque.clear"

    STORES_VIEW = "stores.view"
    STORES_ITEM_MANAGE = "stores.item.manage"
    STORES_PURCHASE_MANAGE = "stores.purchase.manage"
    STORES_PURCHASE_APPROVE = "stores.purchase.approve"
    STORES_SALE_MANAGE = "stores.sale.manage"
    STORES_OUTWARD_MANAGE = "stores.outward.manage"
    STORES_INWARD_MANAGE = "stores.inward.manage"
    STORES_STOCK_MANAGE = "stores.stock.manage"
    STORES_REPORT_VIEW = "stores.report.view"
    STORES_REPORT_EXPORT = "stores.report.export"

    # ── Student Expenses ────────────────────────────────────────────
    STUDENT_EXPENSES_VIEW = "student-expenses.view"
    STUDENT_EXPENSES_MANAGE = "student-expenses.manage"
    STUDENT_EXPENSES_DEPOSIT = "student-expenses.deposit"
    STUDENT_EXPENSES_PAYBACK_APPROVE = "student-expenses.payback.approve"
    STUDENT_EXPENSES_ATTENDANCE = "student-expenses.attendance"
    STUDENT_EXPENSES_REPORT_VIEW = "student-expenses.report.view"
    STUDENT_EXPENSES_REPORT_EXPORT = "student-expenses.report.export"
    ACCOUNTS_REPORT_VIEW = "accounts.report.view"

    # ── Stores ──────────────────────────────────────────────────────
    ACCOUNTS_REPORT_EXPORT = "accounts.report.export"
    ACCOUNTS_SETTINGS_MANAGE = "accounts.settings.manage"
    IDCARD_VIEW = "idcard.view"
    IDCARD_ISSUE = "idcard.issue"
    IDCARD_MANAGE = "idcard.manage"
    RFID_INVENTORY = "rfid.inventory"
    RFID_ASSIGN = "rfid.assign"
    RFID_SUSPEND = "rfid.suspend"
    RFID_REISSUE = "rfid.reissue"
    RFID_RETIRE = "rfid.retire"
    RFID_LOOKUP = "rfid.lookup"
    RFID_SIMULATE = "rfid.simulate"
    EMPLOYEE_VIEW = "employee.view"
    EMPLOYEE_MANAGE = "employee.manage"
    EMPLOYEE_ONBOARDING = "employee.onboarding"
    ACCOUNTS_AUDIT_VIEW = "accounts.audit.view"


#: Each coarse capability is the alias of exactly one enforcement
#: permission. This is the single place the two vocabularies meet.
CAPABILITY_PERMISSION: dict[Capability, Permission] = {
    Capability.ATTENDANCE_MARK: Permission.ATTENDANCE_OVERRIDE,
    Capability.ATTENDANCE_VIEW: Permission.ATTENDANCE_VIEW,
    Capability.TIMETABLE_VIEW: Permission.TIMETABLE_VIEW,
    Capability.TIMETABLE_PUBLISH: Permission.TIMETABLE_PUBLISH,
    Capability.SESSION_CREATE: Permission.SESSION_CREATE,
    Capability.REPORT_VIEW: Permission.REPORT_VIEW,
    Capability.REPORT_EXPORT: Permission.REPORT_EXPORT,
    Capability.STUDENT_VIEW: Permission.STUDENT_VIEW,
    Capability.FACULTY_VIEW: Permission.FACULTY_VIEW,
    Capability.BOARD_DISPLAY: Permission.SMARTBOARD_VIEW,
    Capability.BOARD_UPDATE: Permission.SMARTBOARD_MANAGE,
    Capability.EXAMS_SCHEDULE: Permission.EXAM_SCHEDULE,
    Capability.EXAMS_VIEW: Permission.EXAM_VIEW,
    Capability.FEES_VIEW: Permission.FEE_VIEW,
    Capability.FEES_RECONCILE: Permission.FEE_MANAGE,
    Capability.ADMISSIONS_VERIFY: Permission.ADMISSION_APPROVE,
    Capability.OFFICE_WORKFLOW: Permission.WORKFLOW_ACT,
    Capability.NOTIFY_SEND: Permission.NOTIFICATION_SEND,
    Capability.LEAVE_APPROVE: Permission.LEAVE_APPROVE,
    Capability.SETTINGS_EDIT: Permission.CONFIG_UPDATE,
    Capability.USER_MANAGE: Permission.USER_UPDATE,
    Capability.ACCESS_ASSIGN: Permission.ACCESS_ASSIGN,
    Capability.KITCHEN_VIEW: Permission.KITCHEN_VIEW,
    Capability.KITCHEN_MEMBER_MANAGE: Permission.KITCHEN_MEMBER_MANAGE,
    Capability.KITCHEN_MENU_MANAGE: Permission.KITCHEN_MENU_MANAGE,
    Capability.KITCHEN_RECIPE_MANAGE: Permission.KITCHEN_RECIPE_MANAGE,
    Capability.KITCHEN_INGREDIENT_MANAGE: Permission.KITCHEN_INGREDIENT_MANAGE,
    Capability.KITCHEN_STOCK_VIEW: Permission.KITCHEN_STOCK_VIEW,
    Capability.KITCHEN_STOCK_POST: Permission.KITCHEN_STOCK_POST,
    Capability.KITCHEN_PLAN_MANAGE: Permission.KITCHEN_PLAN_MANAGE,
    Capability.KITCHEN_PLAN_APPROVE: Permission.KITCHEN_PLAN_APPROVE,
    Capability.KITCHEN_PURCHASE_MANAGE: Permission.KITCHEN_PURCHASE_MANAGE,
    Capability.KITCHEN_PURCHASE_APPROVE: Permission.KITCHEN_PURCHASE_APPROVE,
    Capability.KITCHEN_ISSUE_POST: Permission.KITCHEN_ISSUE_POST,
    Capability.KITCHEN_CONSUMPTION_POST: Permission.KITCHEN_CONSUMPTION_POST,
    Capability.KITCHEN_WASTAGE_POST: Permission.KITCHEN_WASTAGE_POST,
    Capability.KITCHEN_REPORT_VIEW: Permission.KITCHEN_REPORT_VIEW,
    Capability.KITCHEN_REPORT_EXPORT: Permission.KITCHEN_REPORT_EXPORT,
    Capability.KITCHEN_AUDIT_VIEW: Permission.KITCHEN_AUDIT_VIEW,
    Capability.HOSTEL_VIEW: Permission.HOSTEL_VIEW,
    Capability.HOSTEL_SEAT_MANAGE: Permission.HOSTEL_SEAT_MANAGE,
    Capability.HOSTEL_ALLOCATE: Permission.HOSTEL_ALLOCATE,
    Capability.HOSTEL_REPORT_VIEW: Permission.HOSTEL_REPORT_VIEW,
    Capability.HOSTEL_PLAN_VIEW: Permission.HOSTEL_PLAN_VIEW,
    Capability.HOSTEL_PLAN_MANAGE: Permission.HOSTEL_PLAN_MANAGE,
    Capability.HOSTEL_PLAN_PURCHASE: Permission.HOSTEL_PLAN_PURCHASE,
    Capability.HOSTEL_PLAN_REPORT_VIEW: Permission.HOSTEL_PLAN_REPORT_VIEW,
    Capability.HOSTEL_GUEST_MANAGE: Permission.HOSTEL_GUEST_MANAGE,
    Capability.HOSTEL_BED_AVAILABILITY_VIEW: Permission.HOSTEL_BED_AVAILABILITY_VIEW,
    Capability.HOSTEL_BED_AVAILABILITY_APPROVE: Permission.HOSTEL_BED_AVAILABILITY_APPROVE,
    Capability.ACCOUNTS_VIEW: Permission.ACCOUNTS_VIEW,
    Capability.ACCOUNTS_DASHBOARD_VIEW: Permission.ACCOUNTS_DASHBOARD_VIEW,
    Capability.ACCOUNTS_VOUCHER_CREATE: Permission.ACCOUNTS_VOUCHER_CREATE,
    Capability.ACCOUNTS_VOUCHER_EDIT: Permission.ACCOUNTS_VOUCHER_EDIT,
    Capability.ACCOUNTS_VOUCHER_APPROVE: Permission.ACCOUNTS_VOUCHER_APPROVE,
    Capability.ACCOUNTS_VOUCHER_CANCEL: Permission.ACCOUNTS_VOUCHER_CANCEL,
    Capability.ACCOUNTS_LEDGER_MANAGE: Permission.ACCOUNTS_LEDGER_MANAGE,
    Capability.ACCOUNTS_VEHICLE_EXPENSE_MANAGE: Permission.ACCOUNTS_VEHICLE_EXPENSE_MANAGE,
    Capability.ACCOUNTS_VEHICLE_EXPENSE_APPROVE: Permission.ACCOUNTS_VEHICLE_EXPENSE_APPROVE,
    Capability.ACCOUNTS_VEHICLE_EXPENSE_VIEW: Permission.ACCOUNTS_VEHICLE_EXPENSE_VIEW,
    Capability.ACCOUNTS_VEHICLE_EXPENSE_CREATE: Permission.ACCOUNTS_VEHICLE_EXPENSE_CREATE,
    Capability.ACCOUNTS_VEHICLE_EXPENSE_EDIT: Permission.ACCOUNTS_VEHICLE_EXPENSE_EDIT,
    Capability.ACCOUNTS_VEHICLE_EXPENSE_CANCEL: Permission.ACCOUNTS_VEHICLE_EXPENSE_CANCEL,
    Capability.ACCOUNTS_VEHICLE_EXPENSE_PRINT: Permission.ACCOUNTS_VEHICLE_EXPENSE_PRINT,
    Capability.ACCOUNTS_VEHICLE_EXPENSE_EXPORT: Permission.ACCOUNTS_VEHICLE_EXPENSE_EXPORT,
    Capability.ACCOUNTS_FUEL_MANAGE: Permission.ACCOUNTS_FUEL_MANAGE,
    Capability.ACCOUNTS_FUEL_APPROVE: Permission.ACCOUNTS_FUEL_APPROVE,
    Capability.ACCOUNTS_FUEL_VIEW: Permission.ACCOUNTS_FUEL_VIEW,
    Capability.ACCOUNTS_FUEL_CREATE: Permission.ACCOUNTS_FUEL_CREATE,
    Capability.ACCOUNTS_FUEL_EDIT: Permission.ACCOUNTS_FUEL_EDIT,
    Capability.ACCOUNTS_FUEL_CANCEL: Permission.ACCOUNTS_FUEL_CANCEL,
    Capability.ACCOUNTS_FUEL_PRINT: Permission.ACCOUNTS_FUEL_PRINT,
    Capability.ACCOUNTS_FUEL_EXPORT: Permission.ACCOUNTS_FUEL_EXPORT,
    Capability.ACCOUNTS_CHEQUE_RECONCILE: Permission.ACCOUNTS_CHEQUE_RECONCILE,
    Capability.ACCOUNTS_CHEQUE_VIEW: Permission.ACCOUNTS_CHEQUE_VIEW,
    Capability.ACCOUNTS_CHEQUE_SUBMIT: Permission.ACCOUNTS_CHEQUE_SUBMIT,
    Capability.ACCOUNTS_CHEQUE_EXPORT: Permission.ACCOUNTS_CHEQUE_EXPORT,
    Capability.ACCOUNTS_CHEQUE_CLEAR: Permission.ACCOUNTS_CHEQUE_CLEAR,
    Capability.STORES_VIEW: Permission.STORES_VIEW,
    Capability.STORES_ITEM_MANAGE: Permission.STORES_ITEM_MANAGE,
    Capability.STORES_PURCHASE_MANAGE: Permission.STORES_PURCHASE_MANAGE,
    Capability.STORES_PURCHASE_APPROVE: Permission.STORES_PURCHASE_APPROVE,
    Capability.STORES_SALE_MANAGE: Permission.STORES_SALE_MANAGE,
    Capability.STORES_OUTWARD_MANAGE: Permission.STORES_OUTWARD_MANAGE,
    Capability.STORES_INWARD_MANAGE: Permission.STORES_INWARD_MANAGE,
    Capability.STORES_STOCK_MANAGE: Permission.STORES_STOCK_MANAGE,
    Capability.STORES_REPORT_VIEW: Permission.STORES_REPORT_VIEW,
    Capability.STORES_REPORT_EXPORT: Permission.STORES_REPORT_EXPORT,
    Capability.STUDENT_EXPENSES_VIEW: Permission.STUDENT_EXPENSES_VIEW,
    Capability.STUDENT_EXPENSES_MANAGE: Permission.STUDENT_EXPENSES_MANAGE,
    Capability.STUDENT_EXPENSES_DEPOSIT: Permission.STUDENT_EXPENSES_DEPOSIT,
    Capability.STUDENT_EXPENSES_PAYBACK_APPROVE: Permission.STUDENT_EXPENSES_PAYBACK_APPROVE,
    Capability.STUDENT_EXPENSES_ATTENDANCE: Permission.STUDENT_EXPENSES_ATTENDANCE,
    Capability.STUDENT_EXPENSES_REPORT_VIEW: Permission.STUDENT_EXPENSES_REPORT_VIEW,
    Capability.STUDENT_EXPENSES_REPORT_EXPORT: Permission.STUDENT_EXPENSES_REPORT_EXPORT,
    Capability.ACCOUNTS_REPORT_VIEW: Permission.ACCOUNTS_REPORT_VIEW,
    Capability.ACCOUNTS_REPORT_EXPORT: Permission.ACCOUNTS_REPORT_EXPORT,
    Capability.ACCOUNTS_SETTINGS_MANAGE: Permission.ACCOUNTS_SETTINGS_MANAGE,
    Capability.ACCOUNTS_AUDIT_VIEW: Permission.ACCOUNTS_AUDIT_VIEW,
    Capability.IDCARD_VIEW: Permission.IDCARD_VIEW,
    Capability.IDCARD_ISSUE: Permission.IDCARD_ISSUE,
    Capability.IDCARD_MANAGE: Permission.IDCARD_MANAGE,
    Capability.RFID_INVENTORY: Permission.RFID_INVENTORY,
    Capability.RFID_ASSIGN: Permission.RFID_ASSIGN,
    Capability.RFID_SUSPEND: Permission.RFID_SUSPEND,
    Capability.RFID_REISSUE: Permission.RFID_REISSUE,
    Capability.RFID_RETIRE: Permission.RFID_RETIRE,
    Capability.RFID_LOOKUP: Permission.RFID_LOOKUP,
    Capability.RFID_SIMULATE: Permission.RFID_SIMULATE,
    Capability.EMPLOYEE_VIEW: Permission.EMPLOYEE_VIEW,
    Capability.EMPLOYEE_MANAGE: Permission.EMPLOYEE_UPDATE,
    Capability.EMPLOYEE_ONBOARDING: Permission.EMPLOYEE_ONBOARDING_APPROVE,
}


#: The module that owns each capability, derived from the permission it
#: aliases. Deriving it rather than declaring it is what fixed the
#: ``office`` bug: ``admissions.verify`` and ``office.workflow`` pointed at
#: a module named ``office``, which is not a module, so they sat outside
#: every ceiling and could never be granted - not even explicitly.
CAPABILITY_MODULE: dict[Capability, str] = {
    capability: PERMISSION_MODULE[permission]
    for capability, permission in CAPABILITY_PERMISSION.items()
}


#: Reverse map: permission value -> list of capability codes it grants.
#: Used by roles_service to auto-derive base UI capabilities from granted
#: permissions.  Built from CAPABILITY_PERMISSION so the two never drift.
PERMISSION_TO_CAPABILITIES: dict[str, list[str]] = {}
for _cap, _perm in CAPABILITY_PERMISSION.items():
    PERMISSION_TO_CAPABILITIES.setdefault(_perm.value, []).append(str(_cap.value))


_KITCHEN_MANAGER_CAPABILITIES = frozenset(
    {
        Capability.KITCHEN_VIEW,
        Capability.KITCHEN_MEMBER_MANAGE,
        Capability.KITCHEN_MENU_MANAGE,
        Capability.KITCHEN_RECIPE_MANAGE,
        Capability.KITCHEN_INGREDIENT_MANAGE,
        Capability.KITCHEN_STOCK_VIEW,
        Capability.KITCHEN_STOCK_POST,
        Capability.KITCHEN_PLAN_MANAGE,
        Capability.KITCHEN_PLAN_APPROVE,
        Capability.KITCHEN_PURCHASE_MANAGE,
        Capability.KITCHEN_PURCHASE_APPROVE,
        Capability.KITCHEN_ISSUE_POST,
        Capability.KITCHEN_CONSUMPTION_POST,
        Capability.KITCHEN_WASTAGE_POST,
        Capability.KITCHEN_REPORT_VIEW,
        Capability.KITCHEN_REPORT_EXPORT,
        Capability.KITCHEN_AUDIT_VIEW,
    }
)

_KITCHEN_STORE_CAPABILITIES = frozenset(
    {
        Capability.KITCHEN_VIEW,
        Capability.KITCHEN_INGREDIENT_MANAGE,
        Capability.KITCHEN_STOCK_VIEW,
        Capability.KITCHEN_STOCK_POST,
        Capability.KITCHEN_PURCHASE_MANAGE,
        Capability.KITCHEN_ISSUE_POST,
        Capability.KITCHEN_REPORT_VIEW,
        Capability.STORES_VIEW,
        Capability.STORES_ITEM_MANAGE,
        Capability.STORES_PURCHASE_MANAGE,
        Capability.STORES_SALE_MANAGE,
        Capability.STORES_OUTWARD_MANAGE,
        Capability.STORES_INWARD_MANAGE,
        Capability.STORES_STOCK_MANAGE,
        Capability.STORES_REPORT_VIEW,
        Capability.STUDENT_EXPENSES_VIEW,
        Capability.STUDENT_EXPENSES_DEPOSIT,
        Capability.STUDENT_EXPENSES_ATTENDANCE,
    }
)

_KITCHEN_ACCOUNTANT_CAPABILITIES = frozenset(
    {
        Capability.KITCHEN_VIEW,
        Capability.KITCHEN_STOCK_VIEW,
        Capability.KITCHEN_PURCHASE_APPROVE,
        Capability.KITCHEN_REPORT_VIEW,
        Capability.KITCHEN_REPORT_EXPORT,
        Capability.KITCHEN_AUDIT_VIEW,
    }
)

_KITCHEN_VIEWER_CAPABILITIES = frozenset(
    {
        Capability.KITCHEN_VIEW,
        Capability.KITCHEN_STOCK_VIEW,
        Capability.KITCHEN_REPORT_VIEW,
    }
)

_STUDENT_EXPENSES_ADMIN_CAPABILITIES = frozenset(
    {
        Capability.STUDENT_EXPENSES_VIEW,
        Capability.STUDENT_EXPENSES_MANAGE,
        Capability.STUDENT_EXPENSES_DEPOSIT,
        Capability.STUDENT_EXPENSES_PAYBACK_APPROVE,
        Capability.STUDENT_EXPENSES_ATTENDANCE,
        Capability.STUDENT_EXPENSES_REPORT_VIEW,
        Capability.STUDENT_EXPENSES_REPORT_EXPORT,
    }
)

_HOSTEL_CAPABILITIES = frozenset(
    {
        Capability.HOSTEL_VIEW,
        Capability.HOSTEL_SEAT_MANAGE,
        Capability.HOSTEL_ALLOCATE,
        Capability.HOSTEL_REPORT_VIEW,
    }
)

# Hostel staff own joining plans as well as seat inventory. Kitchen access
# stays with kitchen personas; institution admin keeps only the base hostel
# capabilities (see the explicit admin template entries below).
_HOSTEL_PLAN_CAPABILITIES = frozenset(
    {
        Capability.HOSTEL_PLAN_VIEW,
        Capability.HOSTEL_PLAN_MANAGE,
        Capability.HOSTEL_PLAN_PURCHASE,
        Capability.HOSTEL_PLAN_REPORT_VIEW,
    }
)
# Wardens record attendance through the canonical Attendance Engine and run
# guest check-in/check-out. Temporary bed approval is reserved for the hostel
# administrator persona.
_HOSTEL_WARDEN_OPERATIONS = frozenset(
    {
        Capability.ATTENDANCE_VIEW,
        Capability.ATTENDANCE_MARK,
        Capability.HOSTEL_GUEST_MANAGE,
        Capability.HOSTEL_BED_AVAILABILITY_VIEW,
    }
)
_HOSTEL_ADMIN_OPERATIONS = _HOSTEL_WARDEN_OPERATIONS | frozenset(
    {Capability.HOSTEL_BED_AVAILABILITY_APPROVE}
)
_HOSTEL_ADMIN_CAPABILITIES = (
    _HOSTEL_CAPABILITIES | _HOSTEL_PLAN_CAPABILITIES | _HOSTEL_ADMIN_OPERATIONS
)
_WARDEN_CAPABILITIES = (
    _HOSTEL_CAPABILITIES | _HOSTEL_PLAN_CAPABILITIES | _HOSTEL_WARDEN_OPERATIONS
)

_ACCOUNTS_VIEWER_CAPABILITIES = frozenset(
    {
        Capability.ACCOUNTS_VIEW,
        Capability.ACCOUNTS_DASHBOARD_VIEW,
        Capability.ACCOUNTS_REPORT_VIEW,
        Capability.ACCOUNTS_AUDIT_VIEW,
        Capability.ACCOUNTS_VEHICLE_EXPENSE_VIEW,
        Capability.ACCOUNTS_VEHICLE_EXPENSE_PRINT,
        Capability.ACCOUNTS_FUEL_VIEW,
        Capability.ACCOUNTS_FUEL_PRINT,
        Capability.ACCOUNTS_FUEL_EXPORT,
        Capability.ACCOUNTS_CHEQUE_VIEW,
        Capability.STORES_VIEW,
        Capability.STORES_REPORT_VIEW,
        Capability.STUDENT_EXPENSES_VIEW,
        Capability.STUDENT_EXPENSES_REPORT_VIEW,
    }
)
_ACCOUNTS_ACCOUNTANT_CAPABILITIES = _ACCOUNTS_VIEWER_CAPABILITIES | frozenset(
    {
        Capability.ACCOUNTS_VOUCHER_CREATE,
        Capability.ACCOUNTS_VOUCHER_EDIT,
        Capability.ACCOUNTS_LEDGER_MANAGE,
        Capability.ACCOUNTS_VEHICLE_EXPENSE_MANAGE,
        Capability.ACCOUNTS_VEHICLE_EXPENSE_CREATE,
        Capability.ACCOUNTS_VEHICLE_EXPENSE_EDIT,
        Capability.ACCOUNTS_FUEL_MANAGE,
        Capability.ACCOUNTS_FUEL_CREATE,
        Capability.ACCOUNTS_FUEL_EDIT,
        Capability.ACCOUNTS_FUEL_CANCEL,
        Capability.ACCOUNTS_CHEQUE_RECONCILE,
        Capability.ACCOUNTS_CHEQUE_SUBMIT,
        Capability.ACCOUNTS_CHEQUE_CLEAR,
        Capability.STORES_ITEM_MANAGE,
        Capability.STORES_PURCHASE_MANAGE,
        Capability.STORES_SALE_MANAGE,
        Capability.STORES_OUTWARD_MANAGE,
        Capability.STORES_INWARD_MANAGE,
        Capability.STORES_STOCK_MANAGE,
        Capability.STUDENT_EXPENSES_MANAGE,
        Capability.STUDENT_EXPENSES_DEPOSIT,
        Capability.STUDENT_EXPENSES_ATTENDANCE,
    }
)
_ACCOUNTS_MANAGER_CAPABILITIES = _ACCOUNTS_ACCOUNTANT_CAPABILITIES | frozenset(
    {
        Capability.ACCOUNTS_VOUCHER_APPROVE,
        Capability.ACCOUNTS_VOUCHER_CANCEL,
        Capability.ACCOUNTS_VEHICLE_EXPENSE_APPROVE,
        Capability.ACCOUNTS_VEHICLE_EXPENSE_CANCEL,
        Capability.ACCOUNTS_FUEL_APPROVE,
        Capability.ACCOUNTS_REPORT_EXPORT,
        Capability.ACCOUNTS_VEHICLE_EXPENSE_EXPORT,
        Capability.ACCOUNTS_CHEQUE_EXPORT,
        Capability.STORES_PURCHASE_APPROVE,
        Capability.STORES_REPORT_EXPORT,
        Capability.STUDENT_EXPENSES_PAYBACK_APPROVE,
        Capability.STUDENT_EXPENSES_REPORT_EXPORT,
        Capability.ACCOUNTS_SETTINGS_MANAGE,
    }
)
_ACCOUNTS_ADMIN_CAPABILITIES = _ACCOUNTS_MANAGER_CAPABILITIES | frozenset(
    {Capability.ACCOUNTS_AUDIT_VIEW}
)
_ACCOUNTS_AUDITOR_CAPABILITIES = _ACCOUNTS_VIEWER_CAPABILITIES | frozenset(
    {
        Capability.ACCOUNTS_REPORT_EXPORT,
        Capability.ACCOUNTS_VEHICLE_EXPENSE_EXPORT,
        Capability.ACCOUNTS_CHEQUE_EXPORT,
        Capability.STORES_REPORT_EXPORT,
        Capability.STUDENT_EXPENSES_REPORT_EXPORT,
    }
)


def capabilities_for_modules(modules: frozenset) -> frozenset[Capability]:
    """All capabilities whose owning module is enabled — the ceiling."""
    bought = {str(m) for m in modules}
    return frozenset(c for c, mod in CAPABILITY_MODULE.items() if mod in bought)


ALL_CAPABILITIES: frozenset[Capability] = frozenset(Capability)

# persona -> capabilities. Values are the template default; per-user
# overrides (grants/revokes) are resolved at request time on top.
_ADMIN_OPERATIONS = frozenset(
    {
        Capability.STUDENT_VIEW,
        Capability.FACULTY_VIEW,
        Capability.USER_MANAGE,
        Capability.ACCESS_ASSIGN,
        Capability.SETTINGS_EDIT,
        Capability.REPORT_VIEW,
    }
)

DEFAULT_TEMPLATE = "departmental"

TEMPLATES: dict[str, dict[str, frozenset[Capability]]] = {
    "solo_operator": {
        "principal": ALL_CAPABILITIES,
        "dean": ALL_CAPABILITIES,
        "admin": ALL_CAPABILITIES,
        "hod": frozenset({Capability.TIMETABLE_PUBLISH, Capability.REPORT_VIEW}),
        "faculty": frozenset({Capability.ATTENDANCE_MARK, Capability.ATTENDANCE_VIEW}),
        "student": frozenset({Capability.ATTENDANCE_VIEW, Capability.TIMETABLE_VIEW}),
        "kitchen_manager": _KITCHEN_MANAGER_CAPABILITIES,
        "hostel_admin": _HOSTEL_ADMIN_CAPABILITIES,
        "store_keeper": _KITCHEN_STORE_CAPABILITIES,
        "accountant": _KITCHEN_ACCOUNTANT_CAPABILITIES,
        "viewer": _KITCHEN_VIEWER_CAPABILITIES,
        "warden": _WARDEN_CAPABILITIES,
        "accounts_admin": _ACCOUNTS_ADMIN_CAPABILITIES,
        "accounts_accountant": _ACCOUNTS_ACCOUNTANT_CAPABILITIES,
        "accounts_manager": _ACCOUNTS_MANAGER_CAPABILITIES,
        "accounts_auditor": _ACCOUNTS_AUDITOR_CAPABILITIES,
        "accounts_read_only": _ACCOUNTS_VIEWER_CAPABILITIES,
        "student_expenses_admin": _STUDENT_EXPENSES_ADMIN_CAPABILITIES,
    },
    "departmental": {
        "principal": ALL_CAPABILITIES,
        "dean": ALL_CAPABILITIES - frozenset({Capability.STUDENT_VIEW, Capability.USER_MANAGE}),
        "admin": frozenset(
            {
                Capability.STUDENT_VIEW,
                Capability.FACULTY_VIEW,
                Capability.USER_MANAGE,
                Capability.SETTINGS_EDIT,
                Capability.REPORT_VIEW,
            }
        ) | _HOSTEL_CAPABILITIES | _KITCHEN_MANAGER_CAPABILITIES | _ACCOUNTS_ADMIN_CAPABILITIES,
        "hod": frozenset(
            {
                Capability.TIMETABLE_PUBLISH,
                Capability.REPORT_VIEW,
                Capability.FACULTY_VIEW,
                Capability.LEAVE_APPROVE,
            }
        ),
        "faculty": frozenset(
            {
                Capability.ATTENDANCE_MARK,
                Capability.ATTENDANCE_VIEW,
                Capability.TIMETABLE_VIEW,
                Capability.SESSION_CREATE,
            }
        ),
        "registrar": frozenset(
            {Capability.EXAMS_SCHEDULE, Capability.ADMISSIONS_VERIFY, Capability.OFFICE_WORKFLOW}
        ),
        "accounts": frozenset({Capability.FEES_VIEW, Capability.FEES_RECONCILE})
        | _ACCOUNTS_ACCOUNTANT_CAPABILITIES,
        "kitchen_manager": _KITCHEN_MANAGER_CAPABILITIES,
        "hostel_admin": _HOSTEL_ADMIN_CAPABILITIES,
        "store_keeper": _KITCHEN_STORE_CAPABILITIES,
        "accountant": _KITCHEN_ACCOUNTANT_CAPABILITIES,
        "viewer": _KITCHEN_VIEWER_CAPABILITIES,
        "warden": _WARDEN_CAPABILITIES,
        "accounts_admin": _ACCOUNTS_ADMIN_CAPABILITIES,
        "accounts_accountant": _ACCOUNTS_ACCOUNTANT_CAPABILITIES,
        "accounts_manager": _ACCOUNTS_MANAGER_CAPABILITIES,
        "accounts_auditor": _ACCOUNTS_AUDITOR_CAPABILITIES,
        "accounts_read_only": _ACCOUNTS_VIEWER_CAPABILITIES,
        "student_expenses_admin": _STUDENT_EXPENSES_ADMIN_CAPABILITIES,
    },
    "committee": {
        "principal": ALL_CAPABILITIES,
    },
}

# Committee template completes the picture: office split across people,
# no single operator holding everything except the principal.
TEMPLATES["committee"] = {
    "principal": ALL_CAPABILITIES,
    "dean": ALL_CAPABILITIES - frozenset({Capability.STUDENT_VIEW, Capability.USER_MANAGE}),
    "admin": frozenset(
        {
            Capability.STUDENT_VIEW,
            Capability.USER_MANAGE,
            Capability.SETTINGS_EDIT,
            Capability.REPORT_VIEW,
        }
    ) | _HOSTEL_CAPABILITIES | _KITCHEN_MANAGER_CAPABILITIES | _ACCOUNTS_ADMIN_CAPABILITIES,
    "registrar": frozenset({Capability.ADMISSIONS_VERIFY, Capability.OFFICE_WORKFLOW}),
    "exam_cell": frozenset({Capability.EXAMS_SCHEDULE, Capability.EXAMS_VIEW}),
    "accounts": frozenset({Capability.FEES_VIEW, Capability.FEES_RECONCILE}),
    "hod": frozenset({Capability.TIMETABLE_PUBLISH, Capability.REPORT_VIEW}),
    "faculty": frozenset({Capability.ATTENDANCE_MARK, Capability.ATTENDANCE_VIEW}),
    "kitchen_manager": _KITCHEN_MANAGER_CAPABILITIES,
    "hostel_admin": _HOSTEL_ADMIN_CAPABILITIES,
    "store_keeper": _KITCHEN_STORE_CAPABILITIES,
    "accountant": _KITCHEN_ACCOUNTANT_CAPABILITIES,
    "viewer": _KITCHEN_VIEWER_CAPABILITIES,
    "warden": _WARDEN_CAPABILITIES,
    "accounts_admin": _ACCOUNTS_ADMIN_CAPABILITIES,
    "accounts_accountant": _ACCOUNTS_ACCOUNTANT_CAPABILITIES,
    "accounts_manager": _ACCOUNTS_MANAGER_CAPABILITIES,
    "accounts_auditor": _ACCOUNTS_AUDITOR_CAPABILITIES,
    "accounts_read_only": _ACCOUNTS_VIEWER_CAPABILITIES,
    "student_expenses_admin": _STUDENT_EXPENSES_ADMIN_CAPABILITIES,
}


def default_capabilities(template: str, persona: str) -> frozenset[Capability]:
    """Template default for a persona; unknown persona/template -> empty (fail closed)."""
    return TEMPLATES.get(template, {}).get(persona, frozenset())


async def effective_template(session: Any, institution_id: str | None) -> str:
    """The tenant's stored authority preset, or the safe default.

    One resolver for every reader — the platform matrix, `me/context` and
    `me/capabilities`. A bad or missing setting must never change behaviour
    silently into a different preset, so unknown values fall back to
    ``departmental``.
    """
    if not institution_id:
        return "departmental"
    try:
        from app.core.settings import resolve_setting
        from app.core.tenancy.context import tenant_scope

        # Readers include platform services, which run with no tenant context.
        # Supply one explicitly so the settings read is scoped to this tenant.
        with tenant_scope(institution_id, role="super_admin", status="platform"):
            value = await resolve_setting(
                session, "capability_template", institution_id=institution_id
            )
        return str(value) if value in TEMPLATES else "departmental"
    except Exception:
        return "departmental"


PERSONAS: frozenset[str] = frozenset(
    {
        "principal",
        "admin",
        "dean",
        "hod",
        "faculty",
        "student",
        "registrar",
        "accounts",
        "exam_cell",
        "watchman",
        "kitchen_manager",
        "hostel_admin",
        "store_keeper",
        "accountant",
        "viewer",
        "warden",
        "accounts_admin",
        "accounts_accountant",
        "accounts_manager",
        "accounts_auditor",
        "accounts_read_only",
    }
)
"""Person-types a tenant operator can toggle — user.role values plus office personas."""

# Top authority first. Used for roll-up: when a persona is absent from an
# institution, its capabilities move to the nearest active ancestor.
PERSONA_ORDER: tuple[str, ...] = (
    "principal",
    "admin", "dean", "registrar", "exam_cell", "accounts", "watchman", "student_expenses_admin",
    "hod",
    "faculty",
    "student",
)
PERSONA_PARENT: dict[str, str] = {
    "admin": "principal",
    "dean": "principal",
    "registrar": "principal",
    "exam_cell": "principal",
    "accounts": "principal",
    "watchman": "principal",
"student_expenses_admin": "principal",
    "hod": "dean",
    "faculty": "hod",
    "student": "faculty",
}
TOP_PERSONA = "principal"

ROLE_PERSONA: dict[str, str] = {
    "admin": "admin",
    "principal": "principal",
    "dean": "dean",
    "hod": "hod",
    "faculty": "faculty",
    "student": "student",
    "watchman": "watchman",
"student_expenses_admin": "student_expenses_admin",
}
"""Login role -> capability persona. Office personas are already role keys."""


def persona_for_role(role: str) -> str:
    """The persona a login role maps to in the capability matrix."""
    return ROLE_PERSONA.get(str(role), str(role))


def rollup_target(persona: str, present: dict[str, bool]) -> str:
    """Nearest active ancestor for an absent persona; always ends at principal."""
    parent = PERSONA_PARENT.get(persona, TOP_PERSONA)
    seen: set[str] = set()
    while parent in seen:
        return TOP_PERSONA
    seen.add(parent)
    while parent != TOP_PERSONA and not present.get(parent, False):
        parent = PERSONA_PARENT.get(parent, TOP_PERSONA)
        if parent in seen:
            return TOP_PERSONA
        seen.add(parent)
    return parent


def resolve_capabilities(
    *,
    template: str,
    persona: str,
    modules: frozenset,
    overrides: dict[str, bool] | None = None,
) -> frozenset[Capability]:
    """Effective capabilities: template default ∩ module ceiling, then overrides.

    The module ceiling is the hard limit: a persona cannot hold a capability
    whose module the tenant did not buy, even if a template grants it.
    """
    ceiling = capabilities_for_modules(modules)
    base = default_capabilities(template, persona) & ceiling
    if not overrides:
        return base
    result = set(base)
    for cap, allowed in overrides.items():
        try:
            kind = Capability(cap)
        except ValueError:
            continue
        if allowed:
            if kind in ceiling:
                result.add(kind)
        else:
            result.discard(kind)
    return frozenset(result)


def resolve_structure(
    *,
    template: str,
    modules: frozenset,
    presence: dict[str, bool] | None = None,
    overrides: dict[tuple[str, str], bool] | None = None,
) -> dict[str, frozenset[Capability]]:
    """Effective capabilities for every persona after role roll-up.

    A persona the operator marked ABSENT contributes nothing itself: its
    template capabilities move to the nearest active ancestor (ultimately the
    principal). So an institution with one authority concentrates every
    capability there, while an institution with a full office keeps them split.
    Personas not mentioned in `presence` are present, so nothing changes for
    institutions that have not configured their structure.
    """
    ceiling = capabilities_for_modules(modules)
    presence = presence or {}
    overrides = overrides or {}

    active = {p: bool(presence.get(p, True)) for p in PERSONA_ORDER}
    active[TOP_PERSONA] = True

    effective: dict[str, set[Capability]] = {
        p: set(default_capabilities(template, p) & ceiling) for p in PERSONA_ORDER
    }

    # Deepest first: an absent parent carries up everything already rolled
    # into it from its own absent children.
    for persona in reversed(PERSONA_ORDER):
        if persona == TOP_PERSONA or active[persona]:
            continue
        target = rollup_target(persona, active)
        effective[target] |= effective[persona]
        effective[persona] = set()

    for (persona, code), allowed in overrides.items():
        if persona not in effective or not active.get(persona, False):
            continue
        try:
            kind = Capability(code)
        except ValueError:
            continue
        if allowed:
            if kind in ceiling:
                effective[persona].add(kind)
        else:
            effective[persona].discard(kind)

    return {p: frozenset(caps) for p, caps in effective.items()}


def persona_matrix(
    *,
    template: str,
    modules: frozenset,
    overrides: dict[tuple[str, str], bool] | None = None,
) -> dict[str, dict[str, bool]]:
    """{persona: {capability: allowed}} — the platform edit surface."""
    overrides = overrides or {}
    out: dict[str, dict[str, bool]] = {}
    for persona in sorted(PERSONAS):
        per_persona = {cap: allowed for (p, cap), allowed in overrides.items() if p == persona}
        effective = resolve_capabilities(
            template=template, persona=persona, modules=modules, overrides=per_persona
        )
        out[persona] = {c.value: (c in effective) for c in Capability}
    return out


__all__ = [
    "ALL_CAPABILITIES",
    "CAPABILITY_MODULE",
    "PERSONAS",
    "PERSONA_ORDER",
    "PERSONA_PARENT",
    "TOP_PERSONA",
    "Capability",
    "TEMPLATES",
    "capabilities_for_modules",
    "default_capabilities",
    "persona_matrix",
    "resolve_capabilities",
    "resolve_structure",
    "rollup_target",
]


def template_for_config(config: dict | None) -> str:
    """Resolve a tenant's capability template from module config.

    Unknown or missing values fall back to the documented default so a bad
    override can never widen permissions.
    """
    value = (config or {}).get("capability_template")
    return value if value in TEMPLATES else DEFAULT_TEMPLATE
