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


class UserMode(str, Enum):
    PLATFORM = "platform"  # Default for Super Admin
    INFRASTRUCTURE = "infra"  # For physical mapping
    ACADEMIC = "academic"  # Default for College Admin
    OPERATIONAL = "operational"  # Default for Faculty/Student
