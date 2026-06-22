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
    READY = "READY"
    ACTIVE = "ACTIVE"
    CLOSING = "CLOSING"
    CLOSED = "CLOSED"
    ARCHIVED = "ARCHIVED"

    VALID_TRANSITIONS = {
        IDLE: [PREPARING],
        PREPARING: [IGNITING],
        IGNITING: [READY, ACTIVE],
        READY: [ACTIVE],
        ACTIVE: [CLOSING],
        CLOSING: [CLOSED],
        CLOSED: [ARCHIVED],
        ARCHIVED: [],
    }

    @classmethod
    def can_transition(cls, current: str, target: str) -> bool:
        return target in cls.VALID_TRANSITIONS.get(current, [])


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
