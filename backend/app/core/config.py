from typing import List, Optional

from pydantic import field_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # Core
    ENVIRONMENT: str = "development"
    DEBUG: bool = True
    APP_NAME: str = "IntelliAttend"
    VERSION: str = "4.1.0"
    HOST: str = "0.0.0.0"
    PORT: int = 8000

    # Security
    JWT_SECRET: str = ""
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRES_IN: int = 7200
    JWT_REFRESH_EXPIRES_IN: int = 604800

    # Firebase
    GOOGLE_APPLICATION_CREDENTIALS: str | None = "serviceAccountKey.json"
    FIREBASE_PROJECT_ID: str = ""
    # Firebase Web API key for Identity Toolkit REST calls (credential self-tests).
    # Not a secret — shipped in every SmartBoard client. Also aliased as
    # FIREBASE_API_KEY in the running container for backward compatibility.
    FIREBASE_WEB_API_KEY: str = ""
    # Clock-skew tolerance (seconds) when verifying Firebase ID tokens. Local
    # dev machines can drift a few seconds from Google's clocks, which makes
    # otherwise valid tokens fail with "Token used too early". Production keeps
    # the strict default of 0; dev stacks can raise it via env.
    FIREBASE_CLOCK_SKEW_SECONDS: int = 0

    # Logging & Observability
    LOG_LEVEL: str = "INFO"
    OTEL_ENABLED: bool = False

    # CORS
    CORS_ORIGINS: list[str] = ["http://localhost:5173", "http://localhost:3000"]

    # OTP & Registration
    OTP_LENGTH: int = 6
    OTP_EXPIRY_SECONDS: int = 300

    # Faculty PIN
    FACULTY_PIN_LENGTH: int = 6
    FACULTY_PIN_TTL_HOURS: int = 72

    # Attendance & QR (Handshake Engine)
    QR_SECRET_KEY: str = ""
    QR_TOKEN_EXPIRY_SECONDS: int = 30
    QR_CLOCK_SKEW_TOLERANCE_SECONDS: int = 5
    QR_MAX_NETWORK_DELAY_SECONDS: int = 15
    QR_MAX_OFFLINE_DELAY_SECONDS: int = 3600
    PENDING_SCAN_TTL_HOURS: int = 24

    # Trust Engine
    TRUST_SCORE_ACCEPT: float = 70.0
    TRUST_SCORE_FLAG: float = 40.0
    ROOTED_DEVICE_POLICY: str = "BLOCK"
    PLAY_INTEGRITY_ENABLED: bool = False

    # Monotonic parameters
    MONOTONIC_DRIFT_TOLERANCE_IOS_SECONDS: int = 15
    MONOTONIC_DRIFT_TOLERANCE_ANDROID_SECONDS: int = 5
    MONOTONIC_OFFLINE_DRIFT_MULTIPLIER: float = 24.0
    MONOTONIC_DRIFT_SOFT_FAIL_MULTIPLIER: float = 1.5

    # Rewards / Gamification
    POINTS_QR: int = 50
    POINTS_GPS: int = 40

    # PostgreSQL
    DATABASE_URL: str = ""

    # Redis
    REDIS_ENABLED: bool = False
    REDIS_URL: str = "redis://localhost:6379"
    REDIS_CACHE_TTL_HOURS: int = 24

    # Timezone — used to convert user-selected dates to UTC for DB queries.
    # Must be a valid IANA timezone name (e.g. "Asia/Kolkata", "America/New_York").
    TIMEZONE: str = "Asia/Kolkata"

    # Administrative
    ADMIN_NOTIFICATION_EMAIL: str = "admin@mrcet.ac.in"

    # Email
    EMAIL_ENABLED: bool = False
    OTP_DEBUG_EMAIL: str = ""

    # Version Check
    MINIMUM_REQUIRED_VERSION: str = "1.0.0"
    LATEST_VERSION: str = "1.0.0"
    APK_DOWNLOAD_URL: str | None = None

    # SMTP
    SMTP_HOST: str = ""
    SMTP_USER: str | None = None
    SMTP_PASSWORD: str | None = None
    SMTP_PORT: int = 587

    # R2 Cloud Object Storage
    R2_ACCOUNT_ID: str = ""
    R2_ACCESS_KEY_ID: str = ""
    R2_SECRET_ACCESS_KEY: str = ""
    R2_BUCKET_NAME: str = "intelliattend-assets"

    # ClamAV
    CLAMAV_ENABLED: bool = False
    CLAMAV_HOST: str = "127.0.0.1"
    CLAMAV_PORT: int = 3310
    CLAMAV_TIMEOUT_SECONDS: int = 30

    # WhatsApp (OpenWA Gateway)
    OPENWA_ENABLED: bool = False
    OPENWA_API_URL: str = "http://localhost:2785"
    OPENWA_API_KEY: str = ""
    OPENWA_SESSION_ID: str = "intelliattend"
    # Company WhatsApp account: the SIM paired into the OpenWA gateway session.
    # The gateway session IS the sender of every message (PINs, reports) — this
    # value is never used to send; it is the verification anchor. GET
    # /whatsapp/status warns when the connected session number differs.
    WHATSAPP_SENDER_NUMBER: str = ""  # e.g. "919493615849"
    # Faculty SmartBoard PIN delivery over WhatsApp (individual chats).
    # Effective only when OPENWA_ENABLED=True.
    PIN_WHATSAPP_ENABLED: bool = True
    # Prepended to 10-digit stored phone numbers when building WhatsApp JIDs.
    WHATSAPP_DEFAULT_COUNTRY_CODE: str = "91"

    # WebSocket
    WS_BASE_URL: str = "ws://localhost:8000"
    WS_RECONNECT_DELAY_SECONDS: int = 3

    # Public base URL used to build board-facing absolute URLs (e.g. promo posters).
    # Falls back to the request's own base URL when empty.
    PUBLIC_BASE_URL: str = ""

    # Absolute URL of the public ID-card verification page embedded in card QR
    # codes (e.g. https://panel.example.com/verify). When empty, the platform QR
    # configuration's `verification_url` is used, and local development falls
    # back to the Vite dev server.
    ID_CARD_VERIFY_URL: str = ""

    # Board
    BOARD_TOKEN_EXPIRY_HOURS: int = 4

    # Session sweeper: absolute max age (minutes) for an ACTIVE/IGNITING
    # session before the sweeper force-closes it regardless of slot_id.
    # Covers ad-hoc sessions (slot_id=NULL) and slot-validation fail-open.
    # 180 min = the legacy sweeper's timeout for any active session.
    ACTIVE_SESSION_MAX_AGE_MINUTES: int = 180

    # Metrics
    METRICS_SYSTEM_INTERVAL_SECONDS: int = 60
    METRICS_AUTH_TOKEN: str | None = None
    METRICS_ALLOWED_IPS: str | None = None

    # Cost & Quota Controls
    LEGACY_FALLBACK_ENABLED: bool = False

    # Error Tracking (GlitchTip / Sentry-compatible)
    GLITCHTIP_DSN: str | None = None

    # Distributed Tracing (OTLP-compatible backend e.g. Jaeger, SigNoz)
    OTLP_ENDPOINT: str | None = None

    @field_validator("JWT_SECRET", "QR_SECRET_KEY")
    @classmethod
    def reject_empty_secrets(cls, v: str, info) -> str:
        if not v or v.strip() == "":
            raise ValueError(
                f"{info.field_name} is not set. "
                "Provide a strong secret via .env or environment variable."
            )
        return v

    @field_validator("DATABASE_URL")
    @classmethod
    def reject_empty_db_url(cls, v: str) -> str:
        if not v or v.strip() == "":
            raise ValueError(
                "DATABASE_URL is not set. Provide a valid PostgreSQL connection string via .env."
            )
        return v

    @field_validator("FIREBASE_PROJECT_ID")
    @classmethod
    def reject_empty_firebase_project(cls, v: str) -> str:
        if not v or v.strip() == "":
            raise ValueError(
                "FIREBASE_PROJECT_ID is not set. Provide your Firebase project ID via .env."
            )
        return v

    class Config:
        env_file = ".env"
        case_sensitive = True
        extra = "ignore"


settings = Settings()
