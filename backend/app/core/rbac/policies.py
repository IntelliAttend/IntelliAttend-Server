from app.core.constants import UserRole
from app.core.rbac.permissions import Permission

# Role-based Permission Mapping
# This is the single source of truth for "Who can do What"
ROLE_PERMISSIONS = {
    UserRole.SUPER_ADMIN: [
        Permission.TENANT_CREATE,
        Permission.TENANT_UPDATE,
        Permission.TENANT_VIEW,
        Permission.CONFIG_VIEW,
        Permission.CONFIG_UPDATE,
        Permission.AUDIT_VIEW,
        Permission.ROOM_PROVISION,  # Only allowed if in INFRA mode
        Permission.ROOM_LOCK,
    ],
    UserRole.ADMIN: [  # College Admin
        Permission.COURSE_CREATE,
        Permission.ATTENDANCE_OVERRIDE,
        # Cannot create tenants or provision rooms
    ],
    UserRole.INFRASTRUCTURE_ADMIN: [
        Permission.ROOM_PROVISION,
        Permission.ROOM_LOCK,
    ],
    UserRole.FACULTY: [
        Permission.SESSION_CREATE,
    ],
    UserRole.HOD: [
        Permission.SESSION_CREATE,
        Permission.GATEPASS_ISSUE,
    ],
    UserRole.WATCHMAN: [
        Permission.PERIMETER_SCAN,
        Permission.PERIMETER_SYNC,
        Permission.PERIMETER_LOOKUP,
        Permission.PERIMETER_MANUAL_EXIT,
    ],
    UserRole.STUDENT: [],
}


def has_permission(role: str, permission: Permission) -> bool:
    """Check if a role statically possesses a permission."""
    allowed = ROLE_PERMISSIONS.get(role, [])
    return permission in allowed
