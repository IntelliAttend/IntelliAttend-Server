"""
Application constants for verification and system configuration
"""

# Verification weights (must sum to 1.0)
VERIFICATION_WEIGHTS = {"qr": 0.7, "gps": 0.3}


# Attendance status
class AttendanceStatus:
    PRESENT = "present"
    PENDING = "pending"
    FAILED = "failed"
    ABSENT = "absent"


# User roles
class UserRole:
    STUDENT = "student"
    FACULTY = "faculty"
    HOD = "hod"
    WATCHMAN = "watchman"
    ADMIN = "admin"
    INFRASTRUCTURE_ADMIN = "infrastructure_admin"
    SUPER_ADMIN = "super_admin"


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
    CLOSED = "CLOSED"

    VALID_TRANSITIONS = {
        IDLE: [PREPARING],
        PREPARING: [IGNITING],
        IGNITING: [ACTIVE],
        ACTIVE: [CLOSED],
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
        return status in {cls.IDLE, cls.PREPARING, cls.IGNITING, cls.ACTIVE, cls.CLOSED}

    @classmethod
    def normalize(cls, status: str) -> str:
        """Normalize a status string to canonical uppercase form."""
        if not status:
            return cls.IDLE
        upper = status.upper()
        if upper == "ENDED":
            return cls.CLOSED
        if upper in {cls.IDLE, cls.PREPARING, cls.IGNITING, cls.ACTIVE, cls.CLOSED}:
            return upper
        return cls.IDLE


# QR token configuration
QR_TOKEN_PREFIX = "IATT"  # IntelliAttend Token
QR_SEQUENCE_LENGTH = 6

# GPS configuration
GPS_ACCURACY_THRESHOLD_METERS = 50  # Required accuracy
EARTH_RADIUS_METERS = 6371000  # For Haversine calculation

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
