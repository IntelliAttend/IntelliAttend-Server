from typing import List, Optional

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
    JWT_SECRET: str = "your_jwt_secret_here"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRES_IN: int = 7200
    JWT_REFRESH_EXPIRES_IN: int = 604800
    JWT_REFRESH_ROTATION_ENABLED: bool = True
    RESET_TOKEN_SECRET: str = "your_reset_secret_here"
    
    # Firebase
    GOOGLE_APPLICATION_CREDENTIALS: Optional[str] = "serviceAccountKey.json"
    FIREBASE_PROJECT_ID: str = "your-project-id"
    
    # Logging & Observability
    LOG_LEVEL: str = "INFO"
    OTEL_ENABLED: bool = False
    DEBUG_TELEMETRY_STREAM: bool = False
    
    # CORS — explicit allowlist. Add production admin panel domain via env override.
    # Wildcard removed: incompatible with allow_credentials=True and a security risk.
    CORS_ORIGINS: List[str] = [
        "http://localhost:5173",
        "http://localhost:3000",
        "https://admin.balaseetharamanjaneyulu.com",
    ]
    
    # OTP & Registration
    OTP_LENGTH: int = 6
    OTP_EXPIRY_SECONDS: int = 30

    # Board access token expiry (default 4h for long lab sessions, override for shorter classes)
    BOARD_TOKEN_EXPIRY_HOURS: int = 4
    
    # Attendance & QR (Handshake Engine)
    QR_SECRET_KEY: str = "your_qr_secret_here"
    QR_TOKEN_EXPIRY_SECONDS: int = 30
    QR_CLOCK_SKEW_TOLERANCE_SECONDS: int = 5
    QR_MAX_NETWORK_DELAY_SECONDS: int = 15
    QR_MAX_OFFLINE_DELAY_SECONDS: int = 86400
    PENDING_SCAN_TTL_HOURS: int = 24
    
    # Trust Engine & Geofencing
    GPS_GEOFENCE_RADIUS_METERS: int = 200
    GPS_MAX_ACCURACY_METERS: int = 200
    TRUST_SCORE_ACCEPT: float = 90.0
    TRUST_SCORE_FLAG: float = 70.0
    ROOTED_DEVICE_POLICY: str = "BLOCK"
    PLAY_INTEGRITY_ENABLED: bool = False
    
    # Rewards / Gamification
    POINTS_QR: int = 50
    POINTS_GPS: int = 40

    # Keystore / Hardware-Backed Signing (Gate 0)
    KEYSTORE_ENROLLMENT_ENABLED: bool = True
    KEYSTORE_ATTESTATION_TIMEOUT_SECONDS: int = 60

    # Monotonic Clock Verification (Gate 2)
    MONOTONIC_ANCHOR_TTL_DAYS: int = 90
    MONOTONIC_DRIFT_TOLERANCE_ANDROID_SECONDS: int = 5
    MONOTONIC_DRIFT_TOLERANCE_IOS_SECONDS: int = 15
    MONOTONIC_OFFLINE_DRIFT_MULTIPLIER: float = 3.0

    # Offline / Quarantine (Gate 3 cap)
    OFFLINE_SCORE_CAP: int = 69
    OFFLINE_MAX_QUEUE_SECONDS: int = 3600
    PENDING_AUDIT_MAX_HOURS: int = 24

    # Poison Pill
    POISON_PILL_RATE_LIMIT_HOURS: int = 24
    
    # Redis
    REDIS_ENABLED: bool = False
    REDIS_URL: str = "redis://localhost:6379"
    REDIS_CACHE_TTL_HOURS: int = 24

    @property
    def is_redis_active(self) -> bool:
        """Helper to check if Redis should be enabled based on URL or explicit flag"""
        return self.REDIS_ENABLED or (self.REDIS_URL != "redis://localhost:6379")
    
    # Administrative
    ADMIN_NOTIFICATION_EMAIL: str = "b.b.s.r.anji@gmail.com"
    
    # SMTP (legacy — replaced by Mailtrap)
    SMTP_HOST: Optional[str] = None
    SMTP_USER: Optional[str] = None
    SMTP_PASSWORD: Optional[str] = None
    SMTP_PORT: int = 587

    # Mailtrap
    MAILTRAP_API_TOKEN: Optional[str] = None
    MAILTRAP_SENDER_EMAIL: str = "hello@demomailtrap.co"
    MAILTRAP_SENDER_NAME: str = "IntelliAttend"
    
    # Metrics
    METRICS_SYSTEM_INTERVAL_SECONDS: int = 60

    class Config:
        env_file = ".env"
        case_sensitive = True
        extra = "ignore"

settings = Settings()