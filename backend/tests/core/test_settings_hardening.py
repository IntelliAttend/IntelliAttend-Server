"""Settings — production hardening.

Every rule in `app/core/config.py` that protects a production deployment is
pinned here. The point of these tests is that a **missing or weak setting
must stop the service from starting**, rather than start it and behave
badly.

The pattern each one follows: a default that was harmless on a laptop and
harmful in production, where nothing complained.

    python -m pytest tests/core/test_settings_hardening.py -v
"""

import pytest
from pydantic import ValidationError

from app.core.config import (
    MIN_SECRET_LENGTH,
    PLACEHOLDER_MARKERS,
    Settings,
)

# A secret that satisfies every rule, so each test can vary one thing.
GOOD_SECRET = "k7Qm2Zp9Xr4Tv6Ny8Bc3Df5Gh1Jk0Lm2Ws9"  # noqa: S105 - test value


def _env(**overrides) -> dict[str, object]:
    """A complete, valid environment, with the given overrides applied.

    Values are passed as Python objects, not strings: pydantic-settings
    parses a list field from the environment as JSON, but a list passed
    directly must already be a list.

    Every field a rule depends on is stated here explicitly, including
    DEBUG. `Settings` reads a developer's local `backend/.env`, so a test
    that omitted a field would assert whatever that file happened to say —
    which is how "the default is DEBUG=True" stayed invisible for so long.
    Init settings take priority over the dotenv file, so stating a value
    here makes the test hermetic.
    """
    base: dict[str, object] = {
        "ENVIRONMENT": "development",
        "DEBUG": False,
        "JWT_SECRET": GOOD_SECRET,
        "QR_SECRET_KEY": GOOD_SECRET,
        "FIREBASE_PROJECT_ID": "intelliattend-test",
        "DATABASE_URL": "postgresql+asyncpg://u:p@localhost:5432/db",
        "WS_BASE_URL": "wss://localhost:8000",
        "CORS_ORIGINS": ["https://school.example"],
        "STORAGE_ADAPTER": "r2",
        "R2_ACCOUNT_ID": "test-account",
        "R2_ACCESS_KEY_ID": "test-access-key",  # noqa: S105 - test value
        "R2_SECRET_ACCESS_KEY": "test-secret-key",  # noqa: S105 - test value
        "R2_BUCKET_NAME": "test-bucket",
    }
    base.update(overrides)
    return base


def _build(**overrides) -> Settings:
    return Settings(**_env(**overrides))


class TestSecrets:
    def test_a_good_secret_is_accepted(self):
        settings = _build()
        assert settings.JWT_SECRET == GOOD_SECRET

    def test_a_short_secret_is_rejected(self):
        with pytest.raises(ValidationError) as exc:
            _build(JWT_SECRET="a" * (MIN_SECRET_LENGTH - 1))
        assert "at least" in str(exc.value)

    def test_a_missing_secret_is_rejected(self):
        with pytest.raises(ValidationError):
            _build(JWT_SECRET="")

    @pytest.mark.parametrize("weak", ["secret", "changeme", "password", "123456"])
    def test_well_known_secrets_are_rejected(self, weak):
        with pytest.raises(ValidationError):
            _build(JWT_SECRET=weak)

    @pytest.mark.parametrize("marker", PLACEHOLDER_MARKERS[:6])
    def test_placeholder_values_are_rejected(self, marker):
        """The example file used to ship a literal placeholder that passed.

        `change_me_to_a_long_random_string_min_32_chars` was long enough and
        not on the denylist, so it was deployable as-is. A secret that only
        *looks* configured is the dangerous kind.
        """
        with pytest.raises(ValidationError):
            _build(JWT_SECRET=f"{marker}-{'x' * 40}")

    def test_the_qr_secret_is_held_to_the_same_rule(self):
        """The QR secret signs the handshake payloads. Same rule, same reason."""
        with pytest.raises(ValidationError):
            _build(QR_SECRET_KEY="short")


class TestProductionGuards:
    def test_debug_true_in_production_is_rejected(self):
        """Debug responses leak tracebacks, file paths and settings."""
        with pytest.raises(ValidationError) as exc:
            _build(ENVIRONMENT="production", DEBUG=True)
        assert "DEBUG" in str(exc.value)

    def test_debug_is_off_by_default(self):
        """The default was True, which meant a missing env var leaked errors."""
        settings = Settings(**_env())
        assert settings.DEBUG is False

    def test_debug_true_in_development_is_fine(self):
        assert _build(DEBUG=True).DEBUG is True

    @pytest.mark.parametrize("environment", ["production", "prod", "Production"])
    def test_every_production_spelling_is_guarded(self, environment):
        with pytest.raises(ValidationError):
            _build(ENVIRONMENT=environment, DEBUG=True)

    def test_plaintext_websocket_in_production_is_rejected(self):
        """The WebSocket carries the live attendance session, all day."""
        with pytest.raises(ValidationError) as exc:
            _build(ENVIRONMENT="production", WS_BASE_URL="ws://localhost:8000")
        assert "wss" in str(exc.value)

    def test_wildcard_cors_in_production_is_rejected(self):
        with pytest.raises(ValidationError) as exc:
            _build(ENVIRONMENT="production", CORS_ORIGINS=["*"])
        assert "CORS_ORIGINS" in str(exc.value)

    def test_a_plaintext_websocket_outside_production_is_allowed(self):
        """Local development has no certificate."""
        assert _build(WS_BASE_URL="ws://localhost:8000").WS_BASE_URL.startswith("ws://")

    def test_a_non_websocket_url_is_rejected_everywhere(self):
        with pytest.raises(ValidationError):
            _build(WS_BASE_URL="https://localhost:8000")

    def test_production_with_good_settings_starts(self):
        settings = _build(ENVIRONMENT="production")
        assert settings.ENVIRONMENT == "production"
        assert settings.DEBUG is False

    def test_missing_r2_credentials_in_production_are_rejected(self):
        with pytest.raises(ValidationError) as exc:
            _build(
                ENVIRONMENT="production",
                R2_ACCOUNT_ID="",
                R2_ACCESS_KEY_ID="",
                R2_SECRET_ACCESS_KEY="",
            )
        assert "R2" in str(exc.value)

    def test_local_storage_in_production_is_rejected(self):
        with pytest.raises(ValidationError) as exc:
            _build(ENVIRONMENT="production", STORAGE_ADAPTER="local")
        assert "STORAGE_ADAPTER" in str(exc.value)


class TestStagingR2Required:
    """Staging is production-parity: R2 is mandatory, never local disk."""

    def test_staging_with_complete_r2_config_starts(self):
        settings = _build(ENVIRONMENT="staging")
        assert settings.ENVIRONMENT == "staging"
        assert settings.STORAGE_ADAPTER == "r2"

    def test_staging_without_r2_credentials_is_rejected(self):
        with pytest.raises(ValidationError) as exc:
            _build(
                ENVIRONMENT="staging",
                R2_ACCOUNT_ID="",
                R2_ACCESS_KEY_ID="",
                R2_SECRET_ACCESS_KEY="",
            )
        assert "STORAGE_ADAPTER=r2" in str(exc.value)

    def test_staging_local_storage_is_rejected(self):
        with pytest.raises(ValidationError) as exc:
            _build(ENVIRONMENT="staging", STORAGE_ADAPTER="local")
        assert "STORAGE_ADAPTER" in str(exc.value)

    def test_staging_requires_explicit_bucket(self):
        with pytest.raises(ValidationError) as exc:
            _build(ENVIRONMENT="staging", R2_BUCKET_NAME="")
        assert "R2_BUCKET_NAME" in str(exc.value)

    @pytest.mark.parametrize(
        "bucket",
        ["intelliattend-assets", "intelliattend-production-assets"],
    )
    def test_staging_rejects_production_buckets(self, bucket):
        with pytest.raises(ValidationError) as exc:
            _build(ENVIRONMENT="staging", R2_BUCKET_NAME=bucket)
        assert "production R2 bucket" in str(exc.value)

    def test_production_rejects_staging_bucket(self):
        with pytest.raises(ValidationError) as exc:
            _build(
                ENVIRONMENT="production",
                R2_BUCKET_NAME="intelliattend-staging-assets",
            )
        assert "staging R2 bucket" in str(exc.value)


class TestR2Configuration:
    """Partial R2 config looks configured and fails on every upload."""

    @pytest.mark.parametrize(
        "overrides",
        [
            {"R2_ACCESS_KEY_ID": ""},
            {"R2_SECRET_ACCESS_KEY": ""},
            {"R2_ACCOUNT_ID": ""},
        ],
    )
    def test_partial_credentials_are_rejected(self, overrides):
        with pytest.raises(ValidationError) as exc:
            _build(**overrides)
        assert "all be set together" in str(exc.value)

    def test_empty_credentials_with_r2_adapter_are_rejected(self):
        with pytest.raises(ValidationError) as exc:
            _build(
                R2_ACCOUNT_ID="", R2_ACCESS_KEY_ID="", R2_SECRET_ACCESS_KEY=""
            )
        assert "STORAGE_ADAPTER=r2" in str(exc.value)

    def test_empty_credentials_with_explicit_local_adapter_are_valid(self):
        settings = _build(
            STORAGE_ADAPTER="local",
            R2_ACCOUNT_ID="",
            R2_ACCESS_KEY_ID="",
            R2_SECRET_ACCESS_KEY="",
            R2_BUCKET_NAME="",
        )
        assert settings.STORAGE_ADAPTER == "local"
        assert settings.R2_BUCKET_NAME == ""

    def test_no_hardcoded_default_bucket(self):
        with pytest.raises(ValidationError) as exc:
            _build(R2_BUCKET_NAME="")
        assert "R2_BUCKET_NAME" in str(exc.value)

    def test_r2_values_are_normalized(self):
        settings = _build(
            STORAGE_ADAPTER=" R2 ",
            R2_ACCOUNT_ID=" acct ",
            R2_ACCESS_KEY_ID=" key ",
            R2_SECRET_ACCESS_KEY=" secret ",
            R2_BUCKET_NAME="  test-bucket  ",
        )
        assert settings.STORAGE_ADAPTER == "r2"
        assert settings.R2_ACCOUNT_ID == "acct"
        assert settings.R2_BUCKET_NAME == "test-bucket"

    @pytest.mark.parametrize(
        "bucket",
        ["  ", "IntelliAttend-Assets", "-leading", "trailing-", "has space", "ab"],
    )
    def test_invalid_bucket_names_are_rejected(self, bucket):
        with pytest.raises(ValidationError):
            _build(R2_BUCKET_NAME=bucket)
