"""AUTH-001: the unsigned-token Auth emulator must never run in production."""

import pytest

from app.core.config import (
    PRODUCTION_ENVIRONMENTS,
    Settings,
    assert_emulator_allowed,
    settings,
)


def test_settings_reject_emulator_host_in_production(monkeypatch):
    monkeypatch.delenv("FIREBASE_AUTH_EMULATOR_HOST", raising=False)
    env = next(iter(PRODUCTION_ENVIRONMENTS))
    with pytest.raises(ValueError, match="FIREBASE_AUTH_EMULATOR_HOST"):
        Settings(
            ENVIRONMENT=env,
            DEBUG=False,
            JWT_SECRET="local-dev-jwt-secret-0123456789abcdef0123456789",
            QR_SECRET_KEY="local-dev-qr-secret-0123456789abcdef0123456789",
            FIREBASE_PROJECT_ID="intelliattend-a2564",
            FIREBASE_AUTH_EMULATOR_HOST="127.0.0.1:9099",
            STORAGE_ADAPTER="r2",
            R2_ACCOUNT_ID="test-account",
            R2_ACCESS_KEY_ID="test-access-key",
            R2_SECRET_ACCESS_KEY="test-secret-key",
            R2_BUCKET_NAME="test-bucket",
        )


def test_settings_reject_emulator_env_var_in_production(monkeypatch):
    monkeypatch.setenv("FIREBASE_AUTH_EMULATOR_HOST", "127.0.0.1:9099")
    env = next(iter(PRODUCTION_ENVIRONMENTS))
    with pytest.raises(ValueError, match="FIREBASE_AUTH_EMULATOR_HOST"):
        Settings(
            ENVIRONMENT=env,
            DEBUG=False,
            JWT_SECRET="local-dev-jwt-secret-0123456789abcdef0123456789",
            QR_SECRET_KEY="local-dev-qr-secret-0123456789abcdef0123456789",
            FIREBASE_PROJECT_ID="intelliattend-a2564",
            STORAGE_ADAPTER="r2",
            R2_ACCOUNT_ID="test-account",
            R2_ACCESS_KEY_ID="test-access-key",
            R2_SECRET_ACCESS_KEY="test-secret-key",
            R2_BUCKET_NAME="test-bucket",
        )


def test_assert_emulator_allowed_refuses_runtime_change(monkeypatch):
    monkeypatch.setenv("FIREBASE_AUTH_EMULATOR_HOST", "127.0.0.1:9099")
    monkeypatch.setattr(settings, "ENVIRONMENT", next(iter(PRODUCTION_ENVIRONMENTS)))
    with pytest.raises(RuntimeError, match="forbidden in production"):
        assert_emulator_allowed()


def test_assert_emulator_allowed_in_development(monkeypatch):
    monkeypatch.setenv("FIREBASE_AUTH_EMULATOR_HOST", "127.0.0.1:9099")
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    assert_emulator_allowed() is None
