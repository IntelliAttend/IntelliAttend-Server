import os
import re
from typing import List, Optional

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings

#: Environment names that are treated as production.
PRODUCTION_ENVIRONMENTS = frozenset({"production", "prod"})

#: Environments where object storage must be real Cloudflare R2. Local disk
#: storage is for development only; staging and production fail closed.
R2_REQUIRED_ENVIRONMENTS = PRODUCTION_ENVIRONMENTS | {"staging"}

#: Cloudflare R2 bucket naming rule: 3-63 lowercase letters/digits/hyphens,
#: starting and ending with a letter or digit.
R2_BUCKET_NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$")

#: Bucket naming convention: intelliattend-<environment>-<purpose>.
#: Production keeps its legacy bucket until the explicit cutover; staging must
#: never point at either name, and production must never point at a staging one.
STAGING_R2_BUCKET_PREFIX = "intelliattend-staging-"
PRODUCTION_R2_BUCKET_NAMES = frozenset(
    {"intelliattend-assets", "intelliattend-production-assets"}
)

#: Secrets that are long enough to pass a length check and still be worthless.
WEAK_SECRETS = frozenset(
    {
        "secret",
        "changeme",
        "change-me",
        "password",
        "passw0rd",
        "admin",
        "default",
        "intelliattend",
        "test",
        "123456",
        "12345678",
        "0123456789abcdef",
    }
)

#: The shortest a shared secret may be. 32 characters of entropy is the floor
#: for an HMAC key that is shared between machines.
MIN_SECRET_LENGTH = 32


#: Fragments that mark a value as a placeholder rather than a secret. A real
#: random value will not contain any of these.
PLACEHOLDER_MARKERS = (
    "change_me",
    "changeme",
    "change-me",
    "replace_me",
    "replace-me",
    "your_secret",
    "your-secret",
    "not-for-production",
    "not_for_production",
    "example",
    "placeholder",
    "todo",
)


class Settings(BaseSettings):
    # Core
    ENVIRONMENT: str = "development"
    DEBUG: bool = False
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
    # Local/emulator only. Never set in production: the Auth emulator accepts
    # unsigned tokens, so this must fail closed before any verification path.
    FIREBASE_AUTH_EMULATOR_HOST: str = ""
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

    # Tenant addressing. A new institution gets <slug>.<TENANT_BASE_DOMAIN>.
    # Hostname resolution itself is generic (host.py), so changing the base
    # domain never breaks existing registered domains.
    TENANT_BASE_DOMAIN: str = "intelliattend.app"
    DEFAULT_INSTITUTION_TIMEZONE: str = "Asia/Kolkata"

    # Production must set this to true. Super-admin access is god-mode; a
    # second factor is required before the platform console is available.
    PLATFORM_REQUIRE_MFA: bool = True

    # Hostnames accepted for slug-based tenant resolution. Empty means the
    # configured TENANT_BASE_DOMAIN only. Registered institution_domains rows
    # are always accepted regardless of this list.
    ALLOWED_TENANT_HOST_SUFFIXES: list[str] = []

    # Optional regex for dynamic origin allow-listing (e.g. tenant subdomains).
    # Static CORS_ORIGINS remains authoritative; this never permits "*".
    CORS_ORIGIN_REGEX: str | None = None

    # Shared API gateway hosts (cloudflared ingress, no Workers): on these
    # hosts, X-Forwarded-Host or a DB-validated Origin identifies the tenant.
    SHARED_API_GATEWAY_HOSTS: list[str] = [
        "api.intelliattend.app",
        "api-stage.intelliattend.app",
        "api-staging.intelliattend.app",
        "localhost",
        "127.0.0.1",
    ]

    # OTP & Registration
    OTP_LENGTH: int = 6
    OTP_EXPIRY_SECONDS: int = 300

    # Faculty PIN
    FACULTY_PIN_LENGTH: int = 6

    # Attendance & QR (Handshake Engine)
    QR_SECRET_KEY: str = ""
    QR_TOKEN_EXPIRY_SECONDS: int = 30
    QR_CLOCK_SKEW_TOLERANCE_SECONDS: int = 5
    QR_MAX_NETWORK_DELAY_SECONDS: int = 15
    QR_MAX_OFFLINE_DELAY_SECONDS: int = 3600
    PENDING_SCAN_TTL_HOURS: int = 24

    # Client-supplied epochs: a device clock is metadata, never the authority.
    # Reject epochs beyond either bound relative to server receipt.
    TRANSPORT_EPOCH_FUTURE_SKEW_SECONDS: int = 300
    TRANSPORT_EPOCH_MAX_AGE_SECONDS: int = 86400

    # SmartBoard clock drift beyond this fails closed and demands a re-sync
    # through POST /board/time.
    BOARD_CLOCK_DRIFT_THRESHOLD_MS: int = 3000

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

    # TimeKernel session-time policy (minutes). One configurable policy replaces
    # the old scattered 30 / 120 / 360 magic numbers. See core/timekernel/policy.py.
    SESSION_START_GRACE_MINUTES: int = 30
    SESSION_END_GRACE_MINUTES: int = 30
    SESSION_CLOSED_GRACE_MINUTES: int = 120
    SESSION_OFFLINE_SYNC_GRACE_MINUTES: int = 360

    # Administrative
    ADMIN_NOTIFICATION_EMAIL: str = ""

    # Email
    EMAIL_ENABLED: bool = False
    OTP_DEBUG_EMAIL: str = ""

    # Employee enrollment: joining date is server-generated (enrollment date),
    # never entered by an administrator.
    EMPLOYEE_DJ_AUTO: bool = True

    # Version Check
    MINIMUM_REQUIRED_VERSION: str = "1.0.0"
    LATEST_VERSION: str = "1.0.0"
    APK_DOWNLOAD_URL: str | None = None

    # SMTP
    SMTP_HOST: str = ""
    SMTP_USER: str | None = None
    SMTP_PASSWORD: str | None = None
    SMTP_PORT: int = 587

    # Object storage — provider selected by STORAGE_ADAPTER, never by code
    STORAGE_ADAPTER: str = "r2"  # r2 | local
    STORAGE_LOCAL_PATH: str = ""
    ARTIFACT_TENANT_MAX_BYTES: int = 50 * 1024 * 1024 * 1024  # 50 GB per tenant
    ARTIFACT_USER_MAX_BYTES: int = 5 * 1024 * 1024 * 1024  # 5 GB per user

    # R2 Cloud Object Storage. Bucket is explicit per environment — no shared
    # default that could point staging at the production bucket.
    R2_ACCOUNT_ID: str = ""
    R2_ACCESS_KEY_ID: str = ""
    R2_SECRET_ACCESS_KEY: str = ""
    R2_BUCKET_NAME: str = ""

    # ClamAV
    CLAMAV_ENABLED: bool = False
    CLAMAV_HOST: str = "127.0.0.1"
    CLAMAV_PORT: int = 3310
    CLAMAV_TIMEOUT_SECONDS: int = 30

    # Official question-paper PDF generation (headless Chromium via Playwright)
    PDF_ENABLED: bool = True
    # Playwright channel: "chrome" uses an installed Google Chrome; empty uses
    # Playwright's bundled Chromium (installed with `playwright install chromium`).
    PDF_BROWSER_CHANNEL: str = "chrome"
    PDF_BROWSER_EXECUTABLE: str = ""
    PDF_RENDER_TIMEOUT_SECONDS: int = 90
    PDF_MAX_PAGES: int = 200
    # Optional override for the vendored KaTeX/branding asset directory.
    PDF_ASSETS_DIR: str = ""
    # Off by default: never fetch arbitrary remote URLs while rendering.
    PDF_ALLOW_REMOTE_IMAGES: bool = False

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
    # Guardian phone OTP over the same WhatsApp gateway (individual chats).
    GUARDIAN_OTP_WHATSAPP_ENABLED: bool = True
    # Local/dev only: return the OTP code in the API response so the flow can
    # be proven on localhost/staging without a real WhatsApp number. Never
    # enable in production (the code would leak to anyone who can call send).
    OTP_DEV_ECHO: bool = False
    # Prepended to 10-digit stored phone numbers when building WhatsApp JIDs.
    WHATSAPP_DEFAULT_COUNTRY_CODE: str = "91"

    # Public frontend base URL used when building links sent to guardians (WhatsApp onboarding).
    PUBLIC_APP_URL: str = "http://localhost:5173"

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
    SENTRY_DSN: str | None = None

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

    @field_validator("JWT_SECRET", "QR_SECRET_KEY")
    @classmethod
    def reject_weak_secrets(cls, v: str, info) -> str:
        """A shared secret that is short or obvious is worse than none.

        It looks configured, so nobody notices, and it is the key that signs
        session tokens and QR payloads. The length floor is the minimum; the
        denylist catches the copy-paste values that pass a length check.
        """
        if len(v) < MIN_SECRET_LENGTH:
            raise ValueError(
                f"{info.field_name} must be at least {MIN_SECRET_LENGTH} characters. "
                "Generate one with: python -c \"import secrets; print(secrets.token_urlsafe(48))\""
            )
        if v.strip().lower() in WEAK_SECRETS:
            raise ValueError(
                f"{info.field_name} is a well-known placeholder. "
                "Generate one with: python -c \"import secrets; print(secrets.token_urlsafe(48))\""
            )
        lowered = v.lower()
        for marker in PLACEHOLDER_MARKERS:
            if marker in lowered:
                raise ValueError(
                    f"{info.field_name} looks like a placeholder (it contains "
                    f"{marker!r}). Generate a real one with: "
                    'python -c "import secrets; print(secrets.token_urlsafe(48))"'
                )
        return v

    @field_validator("WS_BASE_URL")
    @classmethod
    def reject_plaintext_websocket_in_production(cls, v: str, info) -> str:
        """A board's WebSocket carries live attendance. It must not be plaintext.

        The SmartBoards are on school networks that are not ours, and the
        socket is long-lived, so a plaintext `ws://` connection exposes the
        session stream for the whole day.
        """
        if not v:
            return v
        if not v.lower().startswith(("ws://", "wss://")):
            raise ValueError("WS_BASE_URL must be a ws:// or wss:// URL.")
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

    @model_validator(mode="after")
    def validate_r2_configuration(self) -> "Settings":
        """Object storage is explicit: no implicit bucket, no silent fallback.

        - Credentials are all-or-nothing: a half-configured R2 looks healthy
          and fails on every upload.
        - Staging and production must use R2; local disk is development-only.
        - The R2 adapter always requires credentials and an explicit bucket.
        """
        adapter = self.STORAGE_ADAPTER.strip().lower()
        if adapter not in {"r2", "local"}:
            raise ValueError("STORAGE_ADAPTER must be 'r2' or 'local'.")

        account, key, secret = (
            self.R2_ACCOUNT_ID.strip(),
            self.R2_ACCESS_KEY_ID.strip(),
            self.R2_SECRET_ACCESS_KEY.strip(),
        )
        self.STORAGE_ADAPTER = adapter
        self.R2_ACCOUNT_ID = account
        self.R2_ACCESS_KEY_ID = key
        self.R2_SECRET_ACCESS_KEY = secret
        self.R2_BUCKET_NAME = self.R2_BUCKET_NAME.strip()
        present = [bool(value) for value in (account, key, secret)]
        if any(present) and not all(present):
            raise ValueError(
                "R2_ACCOUNT_ID, R2_ACCESS_KEY_ID and R2_SECRET_ACCESS_KEY must "
                "all be set together. Leave all three empty only with "
                "STORAGE_ADAPTER=local in development."
            )

        environment = self.ENVIRONMENT.strip().lower()
        if environment in R2_REQUIRED_ENVIRONMENTS and adapter != "r2":
            raise ValueError(
                "STORAGE_ADAPTER must be 'r2' in staging and production; "
                "local disk storage is not allowed."
            )

        if adapter == "r2":
            if not all(present):
                raise ValueError(
                    "R2_ACCOUNT_ID, R2_ACCESS_KEY_ID and R2_SECRET_ACCESS_KEY "
                    "must all be set when STORAGE_ADAPTER=r2."
                )
            bucket = self.R2_BUCKET_NAME
            if not bucket:
                raise ValueError(
                    "R2_BUCKET_NAME must be set explicitly when STORAGE_ADAPTER=r2."
                )
            if not R2_BUCKET_NAME_PATTERN.match(bucket):
                raise ValueError(
                    "R2_BUCKET_NAME must be 3-63 lowercase letters, digits or "
                    "hyphens, and must start and end with a letter or digit."
                )
            if (
                environment == "staging"
                and bucket in PRODUCTION_R2_BUCKET_NAMES
            ):
                raise ValueError(
                    "Staging must not use a production R2 bucket; use a "
                    f"bucket named {STAGING_R2_BUCKET_PREFIX}<purpose>."
                )
            if (
                environment in PRODUCTION_ENVIRONMENTS
                and bucket.startswith(STAGING_R2_BUCKET_PREFIX)
            ):
                raise ValueError(
                    "Production must not use a staging R2 bucket."
                )

        if self.ARTIFACT_TENANT_MAX_BYTES <= 0 or self.ARTIFACT_USER_MAX_BYTES <= 0:
            raise ValueError("Artifact byte limits must be positive.")
        if self.ARTIFACT_USER_MAX_BYTES > self.ARTIFACT_TENANT_MAX_BYTES:
            raise ValueError("A user limit cannot exceed the tenant limit.")
        return self

    @model_validator(mode="after")
    def reject_unsafe_production_settings(self) -> "Settings":
        """A production deployment must not be configured like a laptop.

        Each of these was a default that was safe in development and unsafe
        in production, and none of them produced an error - the service
        started and behaved badly. Now the service refuses to start.
        """
        if self.ENVIRONMENT.strip().lower() not in PRODUCTION_ENVIRONMENTS:
            return self

        if self.DEBUG:
            raise ValueError(
                "DEBUG must be False in production. Debug responses leak "
                "tracebacks, file paths and settings to whoever asks."
            )

        if self.FIREBASE_AUTH_EMULATOR_HOST.strip() or os.getenv("FIREBASE_AUTH_EMULATOR_HOST"):
            raise ValueError(
                "FIREBASE_AUTH_EMULATOR_HOST must not be set in production. "
                "The Auth emulator accepts unsigned tokens; production must "
                "verify real Firebase signatures."
            )
        if self.OTP_DEV_ECHO:
            raise ValueError(
                "OTP_DEV_ECHO must be False in production. It returns the "
                "guardian WhatsApp OTP in the API response to anyone who "
                "can call the send endpoint."
            )

        if self.WS_BASE_URL and not self.WS_BASE_URL.lower().startswith("wss://"):
            raise ValueError(
                "WS_BASE_URL must use wss:// in production. The WebSocket "
                "carries the live attendance session."
            )

        if "*" in self.CORS_ORIGINS:
            raise ValueError(
                "CORS_ORIGINS must not contain '*' in production. "
                "List the origins that actually need the API."
            )

        return self

    class Config:
        env_file = ".env"
        case_sensitive = True
        extra = "ignore"


settings = Settings()


def assert_emulator_allowed() -> None:
    """Fail closed if the Auth emulator is configured in production.

    Firebase's Auth emulator accepts unsigned (alg=none) tokens. The settings
    validator catches this at startup, but Firebase initialisation and every
    verification path must also refuse it in case configuration is changed at
    runtime or the validator was bypassed.
    """
    host = os.getenv("FIREBASE_AUTH_EMULATOR_HOST") or settings.FIREBASE_AUTH_EMULATOR_HOST
    if host and settings.ENVIRONMENT.strip().lower() in PRODUCTION_ENVIRONMENTS:
        raise RuntimeError(
            "FIREBASE_AUTH_EMULATOR_HOST is forbidden in production: the "
            "emulator accepts unsigned tokens."
        )
