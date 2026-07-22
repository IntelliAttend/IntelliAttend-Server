import logging
import os
import sys
from unittest.mock import MagicMock


# Monkey-patch Logger to support event logging
def logger_event(self, event_name: str, **kwargs):
    msg = f"EVENT: {event_name} | " + " ".join(f"{k}={v}" for k, v in kwargs.items())
    self.info(msg, extra={"extra_info": kwargs})

logging.Logger.event = logger_event

# Mock Environment Variables for all tests
os.environ["QR_SECRET_KEY"] = "test_qr_secret_key_for_unit_tests"
os.environ["JWT_SECRET"] = "test_secret_key_for_unit_tests"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ["FIREBASE_PROJECT_ID"] = "intelliattend-a2564"
# Set a dummy path for credentials to avoid some libraries complaining,
# but we will mock the actual client calls.
os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = "/tmp/fake-creds.json"

# --- GLOBAL FIREBASE AUTH MOCKING ---
_fb = MagicMock()
_fb.credentials = MagicMock()
_fb.auth = MagicMock()
_fb.messaging = MagicMock()
_fb.exceptions = MagicMock()
_fb._auth_utils = MagicMock()
sys.modules["firebase_admin"] = _fb
sys.modules["firebase_admin.credentials"] = _fb.credentials
sys.modules["firebase_admin.auth"] = _fb.auth
sys.modules["firebase_admin.messaging"] = _fb.messaging
sys.modules["firebase_admin.exceptions"] = _fb.exceptions
sys.modules["firebase_admin._auth_utils"] = _fb._auth_utils


import pytest

from app.core.observability.tracing import shutdown_observability


@pytest.fixture(scope="session", autouse=True)
def cleanup_observability():
    """Ensure observability is shut down after the test session"""
    yield
    shutdown_observability()
