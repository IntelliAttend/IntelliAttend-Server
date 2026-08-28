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
        Permission.LEAVE_VIEW,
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
    # ── Infrastructure Admin: physical infrastructure ──────────────
    UserRole.INFRASTRUCTURE_ADMIN: [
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
