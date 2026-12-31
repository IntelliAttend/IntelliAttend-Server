from enum import Enum


class Permission(str, Enum):
    # ── Tenant Management ──────────────────────────────────────────
    TENANT_CREATE = "tenant:create"
    TENANT_UPDATE = "tenant:update"
    TENANT_VIEW = "tenant:view"

    # ── Global Config ──────────────────────────────────────────────
    CONFIG_VIEW = "config:view"
    CONFIG_UPDATE = "config:update"

    # ── Audit ──────────────────────────────────────────────────────
    AUDIT_VIEW = "audit:view"

    # ── Department Management ──────────────────────────────────────
    DEPARTMENT_VIEW = "department:view"
    DEPARTMENT_CREATE = "department:create"
    DEPARTMENT_UPDATE = "department:update"

    # ── User Management ────────────────────────────────────────────
    USER_VIEW = "user:view"
    USER_CREATE = "user:create"
    USER_UPDATE = "user:update"
    USER_DELETE = "user:delete"

    # ── Student Management ─────────────────────────────────────────
    STUDENT_VIEW = "student:view"
    STUDENT_CREATE = "student:create"
    STUDENT_UPDATE = "student:update"

    # ── Faculty Management ─────────────────────────────────────────
    FACULTY_VIEW = "faculty:view"
    FACULTY_CREATE = "faculty:create"
    FACULTY_UPDATE = "faculty:update"

    # ── Infrastructure (Phase 2) ───────────────────────────────────
    ROOM_PROVISION = "room:provision"
    ROOM_LOCK = "room:lock"
    ROOM_VIEW = "room:view"

    # ── Academic (Phase 3) ─────────────────────────────────────────
    COURSE_CREATE = "course:create"
    COURSE_VIEW = "course:view"
    CURRICULUM_VIEW = "curriculum:view"
    CURRICULUM_UPDATE = "curriculum:update"
    TIMETABLE_VIEW = "timetable:view"
    TIMETABLE_PUBLISH = "timetable:publish"

    # ── Attendance (Phase 5) ───────────────────────────────────────
    SESSION_CREATE = "session:create"
    SESSION_VIEW = "session:view"
    ATTENDANCE_OVERRIDE = "attendance:override"
    ATTENDANCE_VIEW = "attendance:view"

    # ── Reports ────────────────────────────────────────────────────
    REPORT_VIEW = "report:view"
    REPORT_DEPARTMENT = "report:department"
    REPORT_INSTITUTION = "report:institution"

    # ── Notifications ──────────────────────────────────────────────
    NOTIFICATION_SEND = "notification:send"
    NOTIFICATION_VIEW = "notification:view"

    # ── Gate Pass & Perimeter ──────────────────────────────────────
    GATEPASS_ISSUE = "gatepass:issue"
    PERIMETER_SCAN = "perimeter:scan"
    PERIMETER_SYNC = "perimeter:sync"
    PERIMETER_LOOKUP = "perimeter:lookup"
    PERIMETER_MANUAL_EXIT = "perimeter:manual_exit"

    # ── SmartBoard ─────────────────────────────────────────────────
    SMARTBOARD_VIEW = "smartboard:view"
    SMARTBOARD_MANAGE = "smartboard:manage"
    SMARTBOARD_DISPATCH = "smartboard:dispatch"

    # ── Leave Management ───────────────────────────────────────────
    LEAVE_APPROVE = "leave:approve"
    LEAVE_VIEW = "leave:view"

    # ── Workflow ───────────────────────────────────────────────────
    # The generic approval engine. Workflow-specific gates (admission.approve,
    # refund:approve, tc:issue, ...) are seeded per flow and checked
    # against the actor's capability list, not against a role name.
    WORKFLOW_VIEW = "workflow:view"
    WORKFLOW_ACT = "workflow:act"
    WORKFLOW_ADMIN = "workflow:admin"

    # ── Student Lifecycle ──────────────────────────────────────────
    ADMISSION_SUBMIT = "admission:submit"
    ADMISSION_FEE = "admission:fee"
    ADMISSION_APPROVE = "admission:approve"
    ADMISSION_ENROL = "admission:enrol"
    PROMOTION_APPROVE = "promotion:approve"
    TC_SUBMIT = "tc:submit"
    TC_CLEAR = "tc:clear"
    TC_APPROVE = "tc:approve"
    TC_ISSUE = "tc:issue"
    FEE_VIEW = "fee:view"
    FEE_MANAGE = "fee:manage"
    FEE_COLLECT = "fee:collect"
    REFUND_SUBMIT = "refund:submit"
    REFUND_APPROVE = "refund:approve"
    REFUND_PAY = "refund:pay"
    EXAM_VIEW = "exam:view"
    EXAM_MANAGE = "exam:manage"
    EXAM_SCHEDULE = "exam:schedule"
    EXAM_APPROVE = "exam:approve"
    EXAM_CONDUCT = "exam:conduct"
    EXAM_EVALUATE = "exam:evaluate"
    EXAM_PUBLISH = "exam:publish"
    REPORT_MANAGE = "report:manage"
    REPORT_EXPORT = "report:export"
    DISCIPLINE_VIEW = "discipline:view"
    DISCIPLINE_MANAGE = "discipline:manage"
    WITHDRAWAL_VIEW = "withdrawal:view"
    WITHDRAWAL_APPROVE = "withdrawal:approve"
    INTEGRATION_VIEW = "integration:view"
    INTEGRATION_MANAGE = "integration:manage"
    ACADEMIC_VIEW = "academic:view"
    ACADEMIC_MANAGE = "academic:manage"
    ACCESS_ASSIGN = "access:assign"
    ROLE_MANAGE = "role:manage"
    USER_MANAGE = "user:manage"

    # ── Hostel Management ───────────────────────────────────────────
    HOSTEL_VIEW = "hostel:view"
    HOSTEL_SEAT_MANAGE = "hostel:seat:manage"
    HOSTEL_ALLOCATE = "hostel:allocate"
    HOSTEL_REPORT_VIEW = "hostel:report:view"
    HOSTEL_PLAN_VIEW = "hostel:plan:view"
    HOSTEL_PLAN_MANAGE = "hostel:plan:manage"
    HOSTEL_PLAN_PURCHASE = "hostel:plan:purchase"
    HOSTEL_PLAN_REPORT_VIEW = "hostel:plan:report:view"
    HOSTEL_GUEST_MANAGE = "hostel:guest:manage"
    HOSTEL_BED_AVAILABILITY_VIEW = "hostel:bed:view"
    HOSTEL_BED_AVAILABILITY_APPROVE = "hostel:bed:approve"

    # ── Hostel Kitchen / Food Inventory ─────────────────────────────
    KITCHEN_VIEW = "kitchen:view"
    KITCHEN_MEMBER_MANAGE = "kitchen:member:manage"
    KITCHEN_MENU_MANAGE = "kitchen:menu:manage"
    KITCHEN_RECIPE_MANAGE = "kitchen:recipe:manage"
    KITCHEN_INGREDIENT_MANAGE = "kitchen:ingredient:manage"
    KITCHEN_STOCK_VIEW = "kitchen:stock:view"
    KITCHEN_STOCK_POST = "kitchen:stock:post"
    KITCHEN_PLAN_MANAGE = "kitchen:plan:manage"
    KITCHEN_PLAN_APPROVE = "kitchen:plan:approve"
    KITCHEN_PURCHASE_MANAGE = "kitchen:purchase:manage"
    KITCHEN_PURCHASE_APPROVE = "kitchen:purchase:approve"
    KITCHEN_ISSUE_POST = "kitchen:issue:post"
    KITCHEN_CONSUMPTION_POST = "kitchen:consumption:post"
    KITCHEN_WASTAGE_POST = "kitchen:wastage:post"
    KITCHEN_REPORT_VIEW = "kitchen:report:view"
    KITCHEN_REPORT_EXPORT = "kitchen:report:export"
    KITCHEN_AUDIT_VIEW = "kitchen:audit:view"

    # ── Accounts Management ──────────────────────────────────────────
    ACCOUNTS_VIEW = "accounts:view"
    ACCOUNTS_DASHBOARD_VIEW = "accounts:dashboard:view"
    ACCOUNTS_VOUCHER_CREATE = "accounts:voucher:create"
    ACCOUNTS_VOUCHER_EDIT = "accounts:voucher:edit"
    ACCOUNTS_VOUCHER_APPROVE = "accounts:voucher:approve"
    ACCOUNTS_VOUCHER_CANCEL = "accounts:voucher:cancel"
    ACCOUNTS_LEDGER_MANAGE = "accounts:ledger:manage"
    ACCOUNTS_VEHICLE_EXPENSE_MANAGE = "accounts:vehicle-expense:manage"
    ACCOUNTS_VEHICLE_EXPENSE_APPROVE = "accounts:vehicle-expense:approve"
    ACCOUNTS_VEHICLE_EXPENSE_VIEW = "accounts:vehicle-expense:view"
    ACCOUNTS_VEHICLE_EXPENSE_CREATE = "accounts:vehicle-expense:create"
    ACCOUNTS_VEHICLE_EXPENSE_EDIT = "accounts:vehicle-expense:edit"
    ACCOUNTS_VEHICLE_EXPENSE_CANCEL = "accounts:vehicle-expense:cancel"
    ACCOUNTS_VEHICLE_EXPENSE_PRINT = "accounts:vehicle-expense:print"
    ACCOUNTS_VEHICLE_EXPENSE_EXPORT = "accounts:vehicle-expense:export"
    ACCOUNTS_FUEL_MANAGE = "accounts:fuel:manage"
    ACCOUNTS_FUEL_APPROVE = "accounts:fuel:approve"
    ACCOUNTS_FUEL_VIEW = "accounts:fuel:view"
    ACCOUNTS_FUEL_CREATE = "accounts:fuel:create"
    ACCOUNTS_FUEL_EDIT = "accounts:fuel:edit"
    ACCOUNTS_FUEL_CANCEL = "accounts:fuel:cancel"
    ACCOUNTS_FUEL_PRINT = "accounts:fuel:print"
    ACCOUNTS_FUEL_EXPORT = "accounts:fuel:export"
    ACCOUNTS_CHEQUE_RECONCILE = "accounts:cheque:reconcile"
    ACCOUNTS_CHEQUE_VIEW = "accounts:cheque:view"
    ACCOUNTS_CHEQUE_SUBMIT = "accounts:cheque:submit"
    ACCOUNTS_CHEQUE_EXPORT = "accounts:cheque:export"
    ACCOUNTS_CHEQUE_CLEAR = "accounts:cheque:clear"

    # ── Stores Management ───────────────────────────────────────────
    STORES_VIEW = "stores:view"
    STORES_ITEM_MANAGE = "stores:item:manage"
    STORES_PURCHASE_MANAGE = "stores:purchase:manage"
    STORES_PURCHASE_APPROVE = "stores:purchase:approve"
    STORES_SALE_MANAGE = "stores:sale:manage"
    STORES_OUTWARD_MANAGE = "stores:outward:manage"
    STORES_INWARD_MANAGE = "stores:inward:manage"
    STORES_STOCK_MANAGE = "stores:stock:manage"
    STORES_REPORT_VIEW = "stores:report:view"
    STORES_REPORT_EXPORT = "stores:report:export"

    # ── Student Expenses ────────────────────────────────────────────
    STUDENT_EXPENSES_VIEW = "student-expenses:view"
    STUDENT_EXPENSES_MANAGE = "student-expenses:manage"
    STUDENT_EXPENSES_DEPOSIT = "student-expenses:deposit"
    STUDENT_EXPENSES_PAYBACK_APPROVE = "student-expenses:payback:approve"
    STUDENT_EXPENSES_ATTENDANCE = "student-expenses:attendance"
    STUDENT_EXPENSES_REPORT_VIEW = "student-expenses:report:view"
    STUDENT_EXPENSES_REPORT_EXPORT = "student-expenses:report:export"
    ACCOUNTS_REPORT_VIEW = "accounts:report:view"

    # ── Stores Management ───────────────────────────────────────────
    ACCOUNTS_REPORT_EXPORT = "accounts:report:export"
    ACCOUNTS_SETTINGS_MANAGE = "accounts:settings:manage"
    ADMISSION_VIEW = "admission:view"
    ADMISSION_CANCEL = "admission:cancel"
    ADMISSION_DELETE = "admission:delete"
    EMPLOYEE_VIEW = "employee:view"
    EMPLOYEE_CREATE = "employee:create"
    EMPLOYEE_UPDATE = "employee:update"
    EMPLOYEE_DEACTIVATE = "employee:deactivate"
    EMPLOYEE_REACTIVATE = "employee:reactivate"
    EMPLOYEE_VIEW_INACTIVE = "employee:view_inactive"
    EMPLOYEE_ONBOARDING_INVITE = "employee.onboarding:invite"
    EMPLOYEE_ONBOARDING_REVIEW = "employee.onboarding:review"
    EMPLOYEE_ONBOARDING_APPROVE = "employee.onboarding:approve"
    EMPLOYEE_ATTENDANCE_VIEW = "employee.attendance:view"
    EMPLOYEE_ATTENDANCE_MANAGE = "employee.attendance:manage"
    EMPLOYEE_REPORT_VIEW = "employee.report:view"
    EMPLOYEE_REPORT_EXPORT = "employee.report:export"
    EMPLOYEE_SALARY_VIEW = "employee.salary:view"
    EMPLOYEE_SALARY_MANAGE = "employee.salary:manage"
    EMPLOYEE_COMPLIANCE_VIEW = "employee.compliance:view"
    EMPLOYEE_COMPLIANCE_MANAGE = "employee.compliance:manage"
    EXAM_TEMPLATE_MANAGE = "exam:template_manage"
    EXAM_PAPER_MANAGE = "exam:paper_manage"
    EXAM_PAPER_ASSIGN = "exam:paper_assign"
    EXAM_PAPER_REVIEW = "exam:paper_review"
    EXAM_PAPER_CONTRIBUTE = "exam:paper_contribute"
    IDCARD_VIEW = "idcard:view"
    IDCARD_ISSUE = "idcard:issue"
    IDCARD_MANAGE = "idcard:manage"
    RFID_INVENTORY = "rfid:inventory"
    RFID_ASSIGN = "rfid:assign"
    RFID_SUSPEND = "rfid:suspend"
    RFID_REISSUE = "rfid:reissue"
    RFID_RETIRE = "rfid:retire"
    RFID_LOOKUP = "rfid:lookup"
    RFID_SIMULATE = "rfid:simulate"
    ACCOUNTS_AUDIT_VIEW = "accounts:audit:view"


class UserMode(str, Enum):
    PLATFORM = "platform"  # Default for Super Admin
    INFRASTRUCTURE = "infra"  # For physical mapping
    ACADEMIC = "academic"  # Default for College Admin
    OPERATIONAL = "operational"  # Default for Faculty/Student


# ── Which module owns which permission ────────────────────────────────────
#
# A permission is only grantable inside a campus that bought the module
# that owns it. This is the ceiling: the institution's module set decides
# what may be granted at all, and an institution's own role configuration
# decides who holds it.
#
# The mapping is code, not data, for the same reason the permission list
# is code: a permission that no route enforces is a promise the system
# cannot keep. What an institution may *grant* is data (see
# `institution_role_permissions`).
#
# Every entry of `Permission` must appear here. The test
# `test_every_permission_belongs_to_a_module` holds that line.
PERMISSION_MODULE: dict[Permission, str] = {
    # ── administration (the operator surface) ──
    Permission.TENANT_CREATE: "admin_console",
    Permission.TENANT_UPDATE: "admin_console",
    Permission.TENANT_VIEW: "admin_console",
    Permission.CONFIG_VIEW: "admin_console",
    Permission.CONFIG_UPDATE: "admin_console",
    Permission.AUDIT_VIEW: "admin_console",
    Permission.DEPARTMENT_VIEW: "admin_console",
    Permission.DEPARTMENT_CREATE: "admin_console",
    Permission.DEPARTMENT_UPDATE: "admin_console",
    Permission.USER_VIEW: "admin_console",
    Permission.USER_CREATE: "admin_console",
    Permission.USER_UPDATE: "admin_console",
    Permission.USER_DELETE: "admin_console",
    Permission.ROOM_PROVISION: "admin_console",
    Permission.ROOM_LOCK: "admin_console",
    Permission.ROOM_VIEW: "admin_console",
    Permission.REPORT_VIEW: "admin_console",
    Permission.REPORT_DEPARTMENT: "admin_console",
    Permission.REPORT_INSTITUTION: "admin_console",
    Permission.REPORT_MANAGE: "admin_console",
    Permission.REPORT_EXPORT: "admin_console",
    Permission.WORKFLOW_VIEW: "admin_console",
    Permission.WORKFLOW_ACT: "admin_console",
    Permission.WORKFLOW_ADMIN: "admin_console",
    Permission.PROMOTION_APPROVE: "admin_console",
    Permission.TC_SUBMIT: "admin_console",
    Permission.TC_CLEAR: "admin_console",
    Permission.TC_APPROVE: "admin_console",
    Permission.TC_ISSUE: "admin_console",
    Permission.DISCIPLINE_VIEW: "admin_console",
    Permission.DISCIPLINE_MANAGE: "admin_console",
    Permission.WITHDRAWAL_VIEW: "admin_console",
    Permission.WITHDRAWAL_APPROVE: "admin_console",
    Permission.INTEGRATION_VIEW: "admin_console",
    Permission.INTEGRATION_MANAGE: "admin_console",
    Permission.ACADEMIC_VIEW: "admin_console",
    Permission.ACADEMIC_MANAGE: "admin_console",
    Permission.GATEPASS_ISSUE: "admin_console",
    # ── the academic graph ──
    Permission.STUDENT_VIEW: "attendance_core",
    Permission.STUDENT_CREATE: "attendance_core",
    Permission.STUDENT_UPDATE: "attendance_core",
    Permission.FACULTY_VIEW: "attendance_core",
    Permission.FACULTY_CREATE: "attendance_core",
    Permission.FACULTY_UPDATE: "attendance_core",
    Permission.COURSE_CREATE: "attendance_core",
    Permission.COURSE_VIEW: "attendance_core",
    Permission.SESSION_CREATE: "attendance_core",
    Permission.SESSION_VIEW: "attendance_core",
    Permission.ATTENDANCE_OVERRIDE: "attendance_core",
    Permission.ATTENDANCE_VIEW: "attendance_core",
    Permission.TIMETABLE_VIEW: "attendance_core",
    Permission.TIMETABLE_PUBLISH: "attendance_core",
    # ── curriculum ──
    Permission.CURRICULUM_VIEW: "syllabus",
    Permission.CURRICULUM_UPDATE: "syllabus",
    # ── the student lifecycle ──
    Permission.ADMISSION_SUBMIT: "admissions",
    Permission.ADMISSION_FEE: "admissions",
    Permission.ADMISSION_APPROVE: "admissions",
    Permission.ADMISSION_ENROL: "admissions",
    # ── money ──
    Permission.FEE_VIEW: "fees",
    Permission.FEE_MANAGE: "fees",
    Permission.FEE_COLLECT: "fees",
    Permission.REFUND_SUBMIT: "fees",
    Permission.REFUND_APPROVE: "fees",
    Permission.REFUND_PAY: "fees",
    # ── examinations ──
    Permission.EXAM_VIEW: "examinations",
    Permission.EXAM_MANAGE: "examinations",
    Permission.EXAM_SCHEDULE: "examinations",
    Permission.EXAM_APPROVE: "examinations",
    Permission.EXAM_CONDUCT: "examinations",
    Permission.EXAM_EVALUATE: "examinations",
    Permission.EXAM_PUBLISH: "examinations",
    # ── notifications ──
    Permission.NOTIFICATION_SEND: "notifications",
    Permission.NOTIFICATION_VIEW: "notifications",
    # ── leaves ──
    Permission.LEAVE_APPROVE: "leaves",
    Permission.LEAVE_VIEW: "leaves",
    # ── the classroom board ──
    Permission.SMARTBOARD_VIEW: "smartboard",
    Permission.SMARTBOARD_MANAGE: "smartboard",
    Permission.SMARTBOARD_DISPATCH: "smartboard",
    # ── the perimeter ──
    Permission.PERIMETER_SCAN: "campus_perimeter",
    Permission.PERIMETER_SYNC: "campus_perimeter",
    Permission.PERIMETER_LOOKUP: "campus_perimeter",
    Permission.PERIMETER_MANUAL_EXIT: "campus_perimeter",
    # ── administration alias ──
    Permission.ACCESS_ASSIGN: "admin_console",
    Permission.ROLE_MANAGE: "admin_console",
    Permission.USER_MANAGE: "admin_console",
    # ── hostel management ──
    Permission.HOSTEL_VIEW: "hostel_seats",
    Permission.HOSTEL_SEAT_MANAGE: "hostel_seats",
    Permission.HOSTEL_ALLOCATE: "hostel_seats",
    Permission.HOSTEL_REPORT_VIEW: "hostel_seats",
    Permission.HOSTEL_PLAN_VIEW: "hostel_seats",
    Permission.HOSTEL_PLAN_MANAGE: "hostel_seats",
    Permission.HOSTEL_PLAN_PURCHASE: "hostel_seats",
    Permission.HOSTEL_PLAN_REPORT_VIEW: "hostel_seats",
    Permission.HOSTEL_GUEST_MANAGE: "hostel_seats",
    Permission.HOSTEL_BED_AVAILABILITY_VIEW: "hostel_seats",
    Permission.HOSTEL_BED_AVAILABILITY_APPROVE: "hostel_seats",
    # ── hostel kitchen ──
    Permission.KITCHEN_VIEW: "kitchen_inventory",
    Permission.KITCHEN_MEMBER_MANAGE: "kitchen_inventory",
    Permission.KITCHEN_MENU_MANAGE: "kitchen_inventory",
    Permission.KITCHEN_RECIPE_MANAGE: "kitchen_inventory",
    Permission.KITCHEN_INGREDIENT_MANAGE: "kitchen_inventory",
    Permission.KITCHEN_STOCK_VIEW: "kitchen_inventory",
    Permission.KITCHEN_STOCK_POST: "kitchen_inventory",
    Permission.KITCHEN_PLAN_MANAGE: "kitchen_inventory",
    Permission.KITCHEN_PLAN_APPROVE: "kitchen_inventory",
    Permission.KITCHEN_PURCHASE_MANAGE: "kitchen_inventory",
    Permission.KITCHEN_PURCHASE_APPROVE: "kitchen_inventory",
    Permission.KITCHEN_ISSUE_POST: "kitchen_inventory",
    Permission.KITCHEN_CONSUMPTION_POST: "kitchen_inventory",
    Permission.KITCHEN_WASTAGE_POST: "kitchen_inventory",
    Permission.KITCHEN_REPORT_VIEW: "kitchen_inventory",
    Permission.KITCHEN_REPORT_EXPORT: "kitchen_inventory",
    Permission.KITCHEN_AUDIT_VIEW: "kitchen_inventory",
    # ── accounts management ──
    Permission.ACCOUNTS_VIEW: "accounts",
    Permission.ACCOUNTS_DASHBOARD_VIEW: "accounts",
    Permission.ACCOUNTS_VOUCHER_CREATE: "accounts",
    Permission.ACCOUNTS_VOUCHER_EDIT: "accounts",
    Permission.ACCOUNTS_VOUCHER_APPROVE: "accounts",
    Permission.ACCOUNTS_VOUCHER_CANCEL: "accounts",
    Permission.ACCOUNTS_LEDGER_MANAGE: "accounts",
    Permission.ACCOUNTS_VEHICLE_EXPENSE_MANAGE: "accounts",
    Permission.ACCOUNTS_VEHICLE_EXPENSE_APPROVE: "accounts",
    Permission.ACCOUNTS_VEHICLE_EXPENSE_VIEW: "accounts",
    Permission.ACCOUNTS_VEHICLE_EXPENSE_CREATE: "accounts",
    Permission.ACCOUNTS_VEHICLE_EXPENSE_EDIT: "accounts",
    Permission.ACCOUNTS_VEHICLE_EXPENSE_CANCEL: "accounts",
    Permission.ACCOUNTS_VEHICLE_EXPENSE_PRINT: "accounts",
    Permission.ACCOUNTS_VEHICLE_EXPENSE_EXPORT: "accounts",
    Permission.ACCOUNTS_FUEL_MANAGE: "accounts",
    Permission.ACCOUNTS_FUEL_APPROVE: "accounts",
    Permission.ACCOUNTS_FUEL_VIEW: "accounts",
    Permission.ACCOUNTS_FUEL_CREATE: "accounts",
    Permission.ACCOUNTS_FUEL_EDIT: "accounts",
    Permission.ACCOUNTS_FUEL_CANCEL: "accounts",
    Permission.ACCOUNTS_FUEL_PRINT: "accounts",
    Permission.ACCOUNTS_FUEL_EXPORT: "accounts",
    Permission.ACCOUNTS_CHEQUE_RECONCILE: "accounts",
    Permission.ACCOUNTS_CHEQUE_VIEW: "accounts",
    Permission.ACCOUNTS_CHEQUE_SUBMIT: "accounts",
    Permission.ACCOUNTS_CHEQUE_EXPORT: "accounts",
    Permission.ACCOUNTS_CHEQUE_CLEAR: "accounts",
    Permission.STORES_VIEW: "stores",
    Permission.STORES_ITEM_MANAGE: "stores",
    Permission.STORES_PURCHASE_MANAGE: "stores",
    Permission.STORES_PURCHASE_APPROVE: "stores",
    Permission.STORES_SALE_MANAGE: "stores",
    Permission.STORES_OUTWARD_MANAGE: "stores",
    Permission.STORES_INWARD_MANAGE: "stores",
    Permission.STORES_STOCK_MANAGE: "stores",
    Permission.STORES_REPORT_VIEW: "stores",
    Permission.STORES_REPORT_EXPORT: "stores",
    Permission.STUDENT_EXPENSES_VIEW: "student_expenses",
    Permission.STUDENT_EXPENSES_MANAGE: "student_expenses",
    Permission.STUDENT_EXPENSES_DEPOSIT: "student_expenses",
    Permission.STUDENT_EXPENSES_PAYBACK_APPROVE: "student_expenses",
    Permission.STUDENT_EXPENSES_ATTENDANCE: "student_expenses",
    Permission.STUDENT_EXPENSES_REPORT_VIEW: "student_expenses",
    Permission.STUDENT_EXPENSES_REPORT_EXPORT: "student_expenses",
    Permission.ACCOUNTS_REPORT_VIEW: "accounts",
    Permission.ACCOUNTS_REPORT_EXPORT: "accounts",
    Permission.ACCOUNTS_SETTINGS_MANAGE: "accounts",
    Permission.ACCOUNTS_AUDIT_VIEW: "accounts",
    Permission.EMPLOYEE_VIEW: "employees",
    Permission.EMPLOYEE_CREATE: "employees",
    Permission.EMPLOYEE_UPDATE: "employees",
    Permission.EMPLOYEE_DEACTIVATE: "employees",
    Permission.EMPLOYEE_REACTIVATE: "employees",
    Permission.EMPLOYEE_VIEW_INACTIVE: "employees",
    Permission.EMPLOYEE_ONBOARDING_INVITE: "employees",
    Permission.EMPLOYEE_ONBOARDING_REVIEW: "employees",
    Permission.EMPLOYEE_ONBOARDING_APPROVE: "employees",
    Permission.EMPLOYEE_ATTENDANCE_VIEW: "employees",
    Permission.EMPLOYEE_ATTENDANCE_MANAGE: "employees",
    Permission.EMPLOYEE_REPORT_VIEW: "employees",
    Permission.EMPLOYEE_REPORT_EXPORT: "employees",
    Permission.EMPLOYEE_SALARY_VIEW: "employees",
    Permission.EMPLOYEE_SALARY_MANAGE: "employees",
    Permission.EMPLOYEE_COMPLIANCE_VIEW: "employees",
    Permission.EMPLOYEE_COMPLIANCE_MANAGE: "employees",
    Permission.IDCARD_VIEW: "id_cards",
    Permission.IDCARD_ISSUE: "id_cards",
    Permission.IDCARD_MANAGE: "id_cards",
    Permission.RFID_INVENTORY: "rfid_access",
    Permission.RFID_ASSIGN: "rfid_access",
    Permission.RFID_SUSPEND: "rfid_access",
    Permission.RFID_REISSUE: "rfid_access",
    Permission.RFID_RETIRE: "rfid_access",
    Permission.RFID_LOOKUP: "rfid_access",
    Permission.RFID_SIMULATE: "rfid_access",
    Permission.ADMISSION_VIEW: "admissions",
    Permission.ADMISSION_CANCEL: "admissions",
    Permission.ADMISSION_DELETE: "admissions",
    Permission.EXAM_TEMPLATE_MANAGE: "examinations",
    Permission.EXAM_PAPER_MANAGE: "examinations",
    Permission.EXAM_PAPER_ASSIGN: "examinations",
    Permission.EXAM_PAPER_REVIEW: "examinations",
    Permission.EXAM_PAPER_CONTRIBUTE: "examinations",
}


# ── Phase 2: Permission action + scope normalization ──────────────────────
from typing import Literal

PermissionAction = Literal[
    "view", "create", "update", "delete", "approve",
    "print", "export", "forward", "special", "platform",
]

_STANDARD_ACTION_SUFFIXES: tuple[tuple[str, str], ...] = (
    ("_VIEW", "view"),
    ("_CREATE", "create"),
    ("_UPDATE", "update"),
    ("_DELETE", "delete"),
    ("_APPROVE", "approve"),
    ("_PRINT", "print"),
    ("_EXPORT", "export"),
    ("_FORWARD", "forward"),
)


def _derive_permission_action(permission: Permission) -> str:
    if permission.name.startswith("TENANT_"):
        return "platform"
    for suffix, action in _STANDARD_ACTION_SUFFIXES:
        if permission.name.endswith(suffix):
            return action
    return "special"


PERMISSION_ACTION_MAP: dict[Permission, tuple[str, str]] = {}
PERMISSION_SCOPE: dict[Permission, str] = {}
for _perm in Permission:
    _action = _derive_permission_action(_perm)
    _scope = "platform" if _action == "platform" else "tenant"
    PERMISSION_ACTION_MAP[_perm] = (PERMISSION_MODULE[_perm], _action)
    PERMISSION_SCOPE[_perm] = _scope
