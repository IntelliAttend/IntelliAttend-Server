"""
Application Configuration using Pydantic Settings
Environment variables loaded from .env file
"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings"""

    # Server
    ENVIRONMENT: str = "development"
    DEBUG: bool = True
    HOST: str = "0.0.0.0"
    PORT: int = 8000

    # Firebase
    FIREBASE_PROJECT_ID: str | None = None
    GOOGLE_APPLICATION_CREDENTIALS: str | None = None
    DATABASE_URL: str | None = None

    # Redis
    REDIS_URL: str = "redis://localhost:6379/0"
    REDIS_CACHE_TTL_HOURS: int = 12
    REDIS_ENABLED: bool = True

    # JWT
    JWT_SECRET: str
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRES_IN: int = 86400  # 24 hours in seconds
    JWT_REFRESH_EXPIRES_IN: int = 604800  # 7 days

    # Session
    SESSION_DURATION_MINUTES: int = 2
    QR_REFRESH_INTERVAL_SECONDS: int = 5
    QR_TOKEN_EXPIRY_SECONDS: int = 7
    QR_MAX_NETWORK_DELAY_SECONDS: int = 30
    QR_MAX_OFFLINE_DELAY_SECONDS: int = 3600
    PENDING_SCAN_TTL_HOURS: int = 24  # How long orphaned scans are kept before expiry
    QR_CLOCK_SKEW_TOLERANCE_SECONDS: int = 2
    OTP_EXPIRY_MINUTES: int = 5
    OTP_EXPIRY_SECONDS: int = 30
    OTP_LENGTH: int = 6

    # Verification Thresholds
    CONFIDENCE_THRESHOLD: float = 0.8
    BLE_RSSI_THRESHOLD: int = -85
    WIFI_RSSI_MIN_DBM: int = -75
    GPS_GEOFENCE_RADIUS_METERS: int = 30  # Tightened from 50m
    GPS_MAX_ACCURACY_METERS: int = 20    # Tightened from 30m
    MIN_BLE_HITS: int = 0
    TRUST_SCORE_ACCEPT: int = 90        # Requires both QR + Good GPS
    TRUST_SCORE_FLAG: int = 50          # Allow if QR is good but GPS is slightly off
    WARM_SCAN_DURATION_MINUTES: int = 3
    SCAN_INTERVAL_SECONDS: int = 30
    SCAN_DURATION_SECONDS: int = 12

    # Verification Weights (V2.0: High-Quality GPS + Dynamic QR Only)
    WEIGHT_QR: float = 0.5
    WEIGHT_BLE: float = 0.0
    WEIGHT_WIFI: float = 0.0
    WEIGHT_GPS: float = 0.5

    # Trust Points (Derived from weights or hardcoded for V2.0)
    POINTS_QR: int = 50
    POINTS_GPS: int = 50
    POINTS_WIFI: int = 0
    POINTS_BLE: int = 0

    # Security
    BCRYPT_ROUNDS: int = 12
    QR_SECRET_KEY: str = "your-secret-key-here-change-in-production"  # For HMAC token signing
    CORS_ORIGINS: list[str] = [
        "http://localhost:8080",
        "http://localhost:5173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5500",
        "http://127.0.0.1:5500",
    ]
    ALLOWED_HOSTS: list[str] = ["*"]

    # Logging
    LOG_LEVEL: str = "DEBUG"
    LOG_FILE: str = "logs/app.log"
    LOG_FORMAT: str = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"

    # Device Binding Security (INT-QR-IDENTITY-001)
    DEVICE_FINGERPRINT_SALT: str = "change_in_production"
    ENFORCE_DEVICE_BINDING: str = "LOG_ONLY"  # LOG_ONLY | SOFT_ENFORCE | FULL_ENFORCE
    ROOTED_DEVICE_POLICY: str = "CONTEXTUAL"  # CONTEXTUAL | BLOCK_ALL | ALLOW_ALL

    # Environment & Infrastructure
    ENV: str = "development"
    BASE_URL: str = "http://localhost:8000"
    PLAY_INTEGRITY_ENABLED: bool = True
    OTLP_ENDPOINT: str | None = None
    OTEL_ENABLED: bool = True
    METRICS_SYSTEM_INTERVAL_SECONDS: int = 15

    # Email Configuration
    SMTP_HOST: str = "smtp.gmail.com"
    SMTP_PORT: int = 587
    SMTP_USER: str | None = None
    SMTP_PASSWORD: str | None = None
    ADMIN_NOTIFICATION_EMAIL: str = "admin-security@mrcet.ac.in"

    model_config = SettingsConfigDict(env_file=".env", case_sensitive=True, extra="ignore")


# Global settings instance
settings = Settings()
