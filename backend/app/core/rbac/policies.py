from app.core.constants import UserRole
from app.core.rbac.permissions import Permission

# ═══════════════════════════════════════════════════════════════════════════
# Role-based Permission Mapping — single source of truth
#
# This maps each role to the set of permissions it possesses.
# The authorize() dependency in authorization.py checks against this map.
# ScopeBuilder handles the ABAC layer (which specific data rows).
# ═══════════════════════════════════════════════════════════════════════════

ROLE_PERMISSIONS: dict[str, list[Permission]] = {
    # ── Super Admin: global access ─────────────────────────────────
    UserRole.SUPER_ADMIN: [
        Permission.TENANT_CREATE,
        Permission.TENANT_UPDATE,
        Permission.TENANT_VIEW,
        Permission.CONFIG_VIEW,
        Permission.CONFIG_UPDATE,
        Permission.AUDIT_VIEW,
        Permission.DEPARTMENT_VIEW,
        Permission.DEPARTMENT_CREATE,
        Permission.DEPARTMENT_UPDATE,
        Permission.USER_VIEW,
        Permission.USER_CREATE,
        Permission.USER_UPDATE,
        Permission.USER_DELETE,
        Permission.STUDENT_VIEW,
        Permission.STUDENT_CREATE,
        Permission.STUDENT_UPDATE,
        Permission.FACULTY_VIEW,
        Permission.FACULTY_CREATE,
        Permission.FACULTY_UPDATE,
        Permission.ROOM_PROVISION,
        Permission.ROOM_LOCK,
        Permission.ROOM_VIEW,
        Permission.COURSE_CREATE,
        Permission.COURSE_VIEW,
        Permission.CURRICULUM_VIEW,
        Permission.CURRICULUM_UPDATE,
        Permission.SESSION_CREATE,
        Permission.SESSION_VIEW,
        Permission.ATTENDANCE_OVERRIDE,
        Permission.ATTENDANCE_VIEW,
        Permission.REPORT_VIEW,
        Permission.REPORT_DEPARTMENT,
        Permission.REPORT_INSTITUTION,
        Permission.NOTIFICATION_SEND,
        Permission.NOTIFICATION_VIEW,
        Permission.SMARTBOARD_VIEW,
        Permission.SMARTBOARD_MANAGE,
        Permission.SMARTBOARD_DISPATCH,
        Permission.LEAVE_APPROVE,
        Permission.LEAVE_VIEW,
    ],
    # ── Principal: institution-wide read, approve leaves ───────────
    UserRole.PRINCIPAL: [
        Permission.DEPARTMENT_VIEW,
        Permission.USER_VIEW,
        Permission.STUDENT_VIEW,
        Permission.FACULTY_VIEW,
        Permission.COURSE_VIEW,
        Permission.CURRICULUM_VIEW,
        Permission.SESSION_VIEW,
        Permission.ATTENDANCE_VIEW,
        Permission.REPORT_VIEW,
        Permission.REPORT_DEPARTMENT,
        Permission.REPORT_INSTITUTION,
        Permission.NOTIFICATION_SEND,
        Permission.NOTIFICATION_VIEW,
        Permission.SMARTBOARD_VIEW,
        Permission.LEAVE_APPROVE,
        Permission.LEAVE_VIEW,
        Permission.EXAM_PAPER_REVIEW,
    ],
    # ── Admin (College Admin): manage academic operations ──────────
    UserRole.ADMIN: [
        Permission.DEPARTMENT_VIEW,
        Permission.USER_VIEW,
        Permission.USER_CREATE,
        Permission.USER_UPDATE,
        Permission.STUDENT_VIEW,
        Permission.STUDENT_CREATE,
        Permission.STUDENT_UPDATE,
        Permission.FACULTY_VIEW,
        Permission.FACULTY_CREATE,
        Permission.FACULTY_UPDATE,
        Permission.COURSE_CREATE,
        Permission.COURSE_VIEW,
        Permission.CURRICULUM_VIEW,
        Permission.CURRICULUM_UPDATE,
        Permission.SESSION_CREATE,
        Permission.SESSION_VIEW,
        Permission.ATTENDANCE_OVERRIDE,
        Permission.ATTENDANCE_VIEW,
        Permission.REPORT_VIEW,
        Permission.REPORT_DEPARTMENT,
        Permission.NOTIFICATION_SEND,
        Permission.NOTIFICATION_VIEW,
        Permission.SMARTBOARD_VIEW,
        Permission.SMARTBOARD_MANAGE,
        Permission.SMARTBOARD_DISPATCH,
        Permission.LEAVE_VIEW,
        Permission.LEAVE_APPROVE,
        Permission.GATEPASS_ISSUE,
        # Campus structure is tenant configuration, not a platform-only act.
        # Without these, a newly provisioned admin cannot create their first
        # campus or edit it, blocking onboarding.
        Permission.DEPARTMENT_CREATE,
        Permission.DEPARTMENT_UPDATE,
        Permission.CONFIG_VIEW,
        Permission.CONFIG_UPDATE,
        # ── the student operating spine ──
        # The administrator runs the campus, so the spine is theirs to
        # operate: admissions, fees, exams, the exit clearance gate,
        # progression, discipline and the workflows that carry them.
        # Without these the console's own screens return
        # INSUFFICIENT_PERMISSIONS for the person who is supposed to use
        # them.
        Permission.WORKFLOW_VIEW,
        Permission.WORKFLOW_ACT,
        Permission.WORKFLOW_ADMIN,
        Permission.ADMISSION_VIEW,
        Permission.ADMISSION_SUBMIT,
        Permission.ADMISSION_FEE,
        Permission.ADMISSION_APPROVE,
        Permission.ADMISSION_CANCEL,
        Permission.ADMISSION_ENROL,
        Permission.ADMISSION_DELETE,
        # employee lifecycle / HR
        Permission.EMPLOYEE_VIEW,
        Permission.EMPLOYEE_CREATE,
        Permission.EMPLOYEE_UPDATE,
        Permission.EMPLOYEE_DEACTIVATE,
        Permission.EMPLOYEE_REACTIVATE,
        Permission.EMPLOYEE_VIEW_INACTIVE,
        Permission.EMPLOYEE_ONBOARDING_INVITE,
        Permission.EMPLOYEE_ONBOARDING_REVIEW,
        Permission.EMPLOYEE_ONBOARDING_APPROVE,
        Permission.EMPLOYEE_ATTENDANCE_VIEW,
        Permission.EMPLOYEE_ATTENDANCE_MANAGE,
        Permission.EMPLOYEE_REPORT_VIEW,
        Permission.EMPLOYEE_REPORT_EXPORT,
        Permission.EMPLOYEE_SALARY_VIEW,
        Permission.EMPLOYEE_SALARY_MANAGE,
        Permission.EMPLOYEE_COMPLIANCE_VIEW,
        Permission.EMPLOYEE_COMPLIANCE_MANAGE,
        Permission.PROMOTION_APPROVE,
        Permission.TC_SUBMIT,
        Permission.TC_CLEAR,
        Permission.TC_APPROVE,
        Permission.TC_ISSUE,
        Permission.FEE_VIEW,
        Permission.FEE_MANAGE,
        Permission.FEE_COLLECT,
        Permission.REFUND_SUBMIT,
        Permission.REFUND_APPROVE,
        Permission.REFUND_PAY,
        Permission.EXAM_VIEW,
        Permission.EXAM_MANAGE,
        Permission.EXAM_SCHEDULE,
        Permission.EXAM_APPROVE,
        Permission.EXAM_CONDUCT,
        Permission.EXAM_EVALUATE,
        Permission.EXAM_PUBLISH,
        Permission.EXAM_TEMPLATE_MANAGE,
        Permission.EXAM_PAPER_MANAGE,
        Permission.EXAM_PAPER_ASSIGN,
        Permission.EXAM_PAPER_REVIEW,
        Permission.EXAM_PAPER_CONTRIBUTE,
        Permission.REPORT_MANAGE,
        Permission.REPORT_EXPORT,
        Permission.REPORT_INSTITUTION,
        Permission.DISCIPLINE_VIEW,
        Permission.DISCIPLINE_MANAGE,
        Permission.WITHDRAWAL_VIEW,
        Permission.WITHDRAWAL_APPROVE,
        Permission.INTEGRATION_VIEW,
        Permission.INTEGRATION_MANAGE,
        Permission.ACADEMIC_VIEW,
        Permission.ACADEMIC_MANAGE,
    ],
    # ── HOD: department-scoped management ──────────────────────────
    UserRole.HOD: [
        Permission.DEPARTMENT_VIEW,
        Permission.STUDENT_VIEW,
        Permission.FACULTY_VIEW,
        Permission.FACULTY_UPDATE,
        Permission.COURSE_VIEW,
        Permission.CURRICULUM_VIEW,
        Permission.CURRICULUM_UPDATE,
        Permission.SESSION_CREATE,
        Permission.SESSION_VIEW,
        Permission.ATTENDANCE_VIEW,
        Permission.REPORT_VIEW,
        Permission.REPORT_DEPARTMENT,
        Permission.NOTIFICATION_SEND,
        Permission.NOTIFICATION_VIEW,
        Permission.SMARTBOARD_VIEW,
        Permission.GATEPASS_ISSUE,
        Permission.LEAVE_APPROVE,
        Permission.LEAVE_VIEW,
        Permission.EXAM_PAPER_REVIEW,
    ],
    # ── Faculty: assigned-class operations ─────────────────────────
    UserRole.FACULTY: [
        Permission.STUDENT_VIEW,
        Permission.COURSE_VIEW,
        Permission.CURRICULUM_VIEW,
        Permission.SESSION_CREATE,
        Permission.SESSION_VIEW,
        Permission.ATTENDANCE_VIEW,
        Permission.NOTIFICATION_VIEW,
        Permission.SMARTBOARD_VIEW,
        Permission.LEAVE_VIEW,
        Permission.EXAM_PAPER_CONTRIBUTE,
    ],
    # ── Student: read-only own data ────────────────────────────────
    UserRole.STUDENT: [
        Permission.COURSE_VIEW,
        Permission.CURRICULUM_VIEW,
        Permission.SESSION_VIEW,
        Permission.ATTENDANCE_VIEW,
        Permission.NOTIFICATION_VIEW,
    ],
    # ── Board: room-scoped operations ──────────────────────────────
    UserRole.BOARD: [
        Permission.SESSION_VIEW,
        Permission.ATTENDANCE_VIEW,
        Permission.NOTIFICATION_VIEW,
        Permission.SMARTBOARD_VIEW,
    ],
    # ── Watchman: perimeter operations only ────────────────────────
    UserRole.WATCHMAN: [
        Permission.PERIMETER_SCAN,
        Permission.PERIMETER_SYNC,
        Permission.PERIMETER_LOOKUP,
        Permission.PERIMETER_MANUAL_EXIT,
        Permission.USER_VIEW,
    ],
    # ── Institution Admin: physical infrastructure ──────────────
    UserRole.INSTITUTION_ADMIN: [
        Permission.ROOM_PROVISION,
        Permission.ROOM_LOCK,
        Permission.ROOM_VIEW,
        Permission.SMARTBOARD_VIEW,
        Permission.SMARTBOARD_MANAGE,
    ],
}


def has_permission(role: str, permission: Permission) -> bool:
    """Check if a role statically possesses a permission."""
    allowed = ROLE_PERMISSIONS.get(role, [])
    return permission in allowed


def get_role_permissions(role: str) -> list[Permission]:
    """Return all permissions for a given role."""
    return ROLE_PERMISSIONS.get(role, [])
