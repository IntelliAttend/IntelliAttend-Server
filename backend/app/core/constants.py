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


# User account status (unified — replaces ad-hoc 'status' + 'account_status' split)
class AccountStatus:
    PENDING_REGISTRATION = "PENDING_REGISTRATION"
    ACTIVE = "ACTIVE"
    LOCKED = "LOCKED"           # Device mismatch; needs reset
    BLOCKED = "BLOCKED"         # Admin/security suspension
    PENDING_RESET = "PENDING_RESET"


# User roles
class UserRole:
    STUDENT = "student"
    FACULTY = "faculty"
    HOD = "hod"
    WATCHMAN = "watchman"
    ADMIN = "admin"
    INFRASTRUCTURE_ADMIN = "infrastructure_admin"
    SUPER_ADMIN = "super_admin"


# Session status — canonical states for ActiveSessions.status.
# Wire format is lowercase across the IntelliAttend contract; mobile clients
# normalise on read.
#   PENDING → IGNITING → ACTIVE → ENDED/COMPLETED/EXPIRED is the lifecycle.
#   ENDED       = faculty/board manually ended the session
#   COMPLETED   = 100% attendance reached (auto-complete)
#   EXPIRED     = time-based sweeper / admin force-end / warming auto-terminate
class SessionStatus:
    PENDING = "pending"
    OTP_PENDING = "otp_pending"
    PRE_ALLOCATED = "pre-allocated"
    SCHEDULED = "scheduled"  # Pre-created from timetable (v5.4)
    IGNITING = "igniting"
    ACTIVE = "active"
    ENDED = "ended"
    EXPIRED = "expired"
    COMPLETED = "completed"


# QR token configuration
QR_TOKEN_PREFIX = "IATT"  # IntelliAttend Token
QR_SEQUENCE_LENGTH = 6

# v7.0 Binary Packing Configuration
V7_TOKEN_LENGTH = 33                # Total chars: "IATT::" (6) + Base64URL (27)
V7_RAW_BYTES = 20                   # Total raw bytes in packed payload
V7_SID_HASH_LEN = 6                 # SHA256(sessionId)[:6] — 48 bits
V7_TIMESTAMP_LEN = 4                # uint32 BE Unix epoch seconds
V7_NONCE_LEN = 2                    # 16-bit random value
V7_HMAC_LEN = 8                     # Truncated HMAC-SHA256 — 64 bits
V7_HEADER_LEN = 12                  # sid_hash(6) + timestamp(4) + nonce(2)

# GPS configuration
GPS_ACCURACY_THRESHOLD_METERS = 200  # Required accuracy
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
