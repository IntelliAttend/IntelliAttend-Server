"""
Application constants for verification and system configuration
"""

# Verification weights (must sum to 1.0)
VERIFICATION_WEIGHTS = {"qr": 1.0}


# Attendance status
class AttendanceStatus:
    PRESENT = "present"
    PENDING = "pending"
    FAILED = "failed"
    ABSENT = "absent"


# User roles — single source of truth, must match DB check constraint
class UserRole:
    STUDENT = "student"
    FACULTY = "faculty"
    HOD = "hod"
    PRINCIPAL = "principal"
    ADMIN = "admin"
    SUPER_ADMIN = "super_admin"
    WATCHMAN = "watchman"
    INFRASTRUCTURE_ADMIN = "infrastructure_admin"
    BOARD = "board"

    # Roles scoped to their own records only
    SELF_SCOPED = frozenset({STUDENT, BOARD})
    # Roles scoped to their department
    DEPARTMENT_SCOPED = frozenset({HOD})
    # Roles scoped to assigned classes
    CLASS_SCOPED = frozenset({FACULTY})
    # Roles with institution-wide read access
    INSTITUTION_SCOPED = frozenset({PRINCIPAL, ADMIN})
    # Roles with global access
    GLOBAL_SCOPED = frozenset({SUPER_ADMIN})
    # Operational roles (watchman, infra admin)
    OPERATIONAL_SCOPED = frozenset({WATCHMAN, INFRASTRUCTURE_ADMIN})

    ALL_ROLES = frozenset(
        {
            STUDENT,
            FACULTY,
            HOD,
            PRINCIPAL,
            ADMIN,
            SUPER_ADMIN,
            WATCHMAN,
            INFRASTRUCTURE_ADMIN,
            BOARD,
        }
    )


# Account status
class AccountStatus:
    ACTIVE = "ACTIVE"
    BLOCKED = "BLOCKED"
    PENDING_REGISTRATION = "PENDING_REGISTRATION"


class SessionStatus:
    IDLE = "IDLE"
    PREPARING = "PREPARING"
    IGNITING = "IGNITING"
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    CLOSED = "CLOSED"

    VALID_TRANSITIONS = {
        IDLE: [PREPARING],
        PREPARING: [IGNITING],
        IGNITING: [ACTIVE, CLOSED],
        ACTIVE: [CLOSED, PAUSED, IGNITING],  # Allow re-ignition for new OTP
        PAUSED: [ACTIVE, CLOSED],
        CLOSED: [],
    }

    @classmethod
    def can_transition(cls, current: str, target: str) -> bool:
        return target in cls.VALID_TRANSITIONS.get(current, [])

    @classmethod
    def assert_can_transition(cls, current: str, target: str) -> None:
        if not cls.can_transition(current, target):
            raise ValueError(
                f"Illegal state transition: {current} -> {target}. "
                f"Allowed: {cls.VALID_TRANSITIONS.get(current, [])}"
            )

    @classmethod
    def is_valid(cls, status: str) -> bool:
        return status in {cls.IDLE, cls.PREPARING, cls.IGNITING, cls.ACTIVE, cls.PAUSED, cls.CLOSED}

    @classmethod
    def normalize(cls, status: str) -> str:
        """Normalize a status string to canonical uppercase form."""
        if not status:
            return cls.IDLE
        upper = status.upper()
        if upper == "ENDED":
            return cls.CLOSED
        if upper in {cls.IDLE, cls.PREPARING, cls.IGNITING, cls.ACTIVE, cls.PAUSED, cls.CLOSED}:
            return upper
        return cls.IDLE


# QR token configuration
QR_TOKEN_PREFIX = "IATT"  # IntelliAttend Token
QR_SEQUENCE_LENGTH = 6

# Error messages
ERROR_MESSAGES = {
    "invalid_credentials": "Invalid username or password",
    "token_expired": "Token has expired",
    "qr_expired": "QR code has expired",
    "confidence_low": "Attendance verification failed - insufficient confidence",
    "already_marked": "Attendance already marked for this session",
    "session_not_found": "Session not found or expired",
    "unauthorized": "Unauthorized access",
}
