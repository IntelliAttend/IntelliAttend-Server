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
os.environ["JWT_SECRET"] = "test_secret_key_for_unit_tests"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ["FIREBASE_PROJECT_ID"] = "intelliattend-a2564"
# Set a dummy path for credentials to avoid some libraries complaining,
# but we will mock the actual client calls.
os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = "/tmp/fake-creds.json"

# --- GLOBAL FIREBASE MOCKING (v5.3.3) ---
from unittest.mock import AsyncMock


# Helper to create an AsyncMock chain for Firestore
def create_firestore_mock():
    # A mock that returns itself for common chainable methods
    # and returns an AsyncMock for terminal methods.
    mock = MagicMock()

    # Terminal awaitable methods
    mock.get = AsyncMock(return_value=MagicMock(exists=False, to_dict=lambda: {}))
    mock.set = AsyncMock()
    mock.update = AsyncMock()
    mock.delete = AsyncMock()

    # Chainable methods return the same mock structure
    mock.collection.return_value = mock
    mock.document.return_value = mock
    mock.where.return_value = mock
    mock.limit.return_value = mock

    # Support for async for in stream
    async def mock_stream_iterator(*args, **kwargs):
        if False:
            yield  # Generator

    mock.stream.return_value.__aiter__ = mock_stream_iterator

    return mock


mock_firestore = MagicMock()
mock_db = create_firestore_mock()
mock_firestore.AsyncClient.return_value = mock_db

# Patch sys.modules to intercept firestore before any app code imports it
sys.modules["google.cloud.firestore"] = mock_firestore
sys.modules["firebase_admin"] = MagicMock()
sys.modules["firebase_admin.credentials"] = MagicMock()
sys.modules["firebase_admin.firestore"] = MagicMock()


import pytest

from app.core.observability.tracing import shutdown_observability


@pytest.fixture(scope="session", autouse=True)
def cleanup_observability():
    """Ensure observability is shut down after the test session"""
    yield
    shutdown_observability()
