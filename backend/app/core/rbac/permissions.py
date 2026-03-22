from enum import Enum


class Permission(str, Enum):
    # Tenant Management
    TENANT_CREATE = "tenant:create"
    TENANT_UPDATE = "tenant:update"
    TENANT_VIEW = "tenant:view"

    # Global Config
    CONFIG_VIEW = "config:view"
    CONFIG_UPDATE = "config:update"

    # Audit
    AUDIT_VIEW = "audit:view"

    # Infrastructure (Phase 2)
    ROOM_PROVISION = "room:provision"
    ROOM_LOCK = "room:lock"

    # Academic (Phase 3)
    COURSE_CREATE = "course:create"

    # Attendance (Phase 5)
    SESSION_CREATE = "session:create"
    ATTENDANCE_OVERRIDE = "attendance:override"

    # Gate Pass & Perimeter (New)
    GATEPASS_ISSUE = "gatepass:issue"
    PERIMETER_SCAN = "perimeter:scan"
    PERIMETER_SYNC = "perimeter:sync"
    PERIMETER_LOOKUP = "perimeter:lookup"
    PERIMETER_MANUAL_EXIT = "perimeter:manual_exit"

class UserMode(str, Enum):
    PLATFORM = "platform"       # Default for Super Admin
    INFRASTRUCTURE = "infra"    # For physical mapping
    ACADEMIC = "academic"       # Default for College Admin
    OPERATIONAL = "operational" # Default for Faculty/Student
