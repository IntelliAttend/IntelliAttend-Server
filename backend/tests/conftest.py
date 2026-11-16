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
#
# The secrets are long enough to satisfy the production strength rules
# (see app/core/config.py): a shared secret that is short or obvious is
# worse than one that is missing, because it looks configured. These are
# test-only values and never leave the machine.
os.environ["QR_SECRET_KEY"] = "test_qr_secret_key_for_unit_tests_only"
os.environ["JWT_SECRET"] = "test_jwt_secret_key_for_unit_tests_only"
# The app builds its engine with `create_async_engine`, so the URL MUST use an
# async driver. A plain "sqlite://" URL makes SQLAlchemy raise
# InvalidRequestError("The asyncio extension requires an async driver") at import
# time, which cascades into every test that imports app.api.v1.session.
#
# The row-level-security tests need a REAL PostgreSQL - SQLite has no row-level
# security at all, so they would prove nothing. Set INTELLIATTEND_TEST_POSTGRES=1
# and point DATABASE_URL at a migrated database to run them:
#
#     INTELLIATTEND_TEST_POSTGRES=1 DATABASE_URL=postgresql://... \
#         python -m pytest tests/tenancy -m postgres
#
# Without that flag the suite stays on in-memory SQLite and the postgres-marked
# tests skip themselves.
if os.environ.get("INTELLIATTEND_TEST_POSTGRES") == "1":
    _pg_url = os.environ.get("DATABASE_URL", "")
    if not _pg_url.startswith("postgres"):
        raise RuntimeError(
            "INTELLIATTEND_TEST_POSTGRES=1 needs DATABASE_URL to point at a "
            f"PostgreSQL database, got {_pg_url!r}"
        )
    # psycopg cannot use Windows' default Proactor event loop in async
    # mode, and the application's session factory is async. The selector
    # loop can, so the tests drive the same code path a Linux production
    # container does.
    if sys.platform == "win32":
        import asyncio

        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
else:
    os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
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


def pytest_addoption(parser):
    parser.addoption(
        "--run-integration",
        action="store_true",
        default=False,
        help="Run integration/performance tests that require live Redis/PostgreSQL.",
    )


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "integration: requires live Redis/PostgreSQL"
    )
    config.addinivalue_line(
        "markers", "performance: long-running performance/soak benchmark"
    )


def pytest_collection_modifyitems(config, items):
    """Skip infra-dependent tests unless --run-integration is passed.

    These suites talk to live Redis/PostgreSQL. Without that infrastructure they
    block indefinitely on connection attempts instead of failing fast, which
    hangs the whole run. Gating them here (a real conftest hook) keeps the
    default `pytest` invocation fast and hermetic.
    """
    if config.getoption("--run-integration"):
        return
    skip_integration = pytest.mark.skip(
        reason="need --run-integration option to run (requires live Redis/PostgreSQL)"
    )
    for item in items:
        if "integration" in item.keywords or "performance" in item.keywords:
            item.add_marker(skip_integration)


@pytest.fixture(scope="session", autouse=True)
def cleanup_observability():
    """Ensure observability is shut down after the test session"""
    yield
    shutdown_observability()
