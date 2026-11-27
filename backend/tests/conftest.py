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
# The app builds its engine with `create_async_engine`, so the URL MUST use an
# async driver. A plain "sqlite://" URL makes SQLAlchemy raise
# InvalidRequestError("The asyncio extension requires an async driver") at import
# time, which cascades into every test that imports app.api.v1.session.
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
import pytest_asyncio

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


@pytest_asyncio.fixture
async def card_db():
    """Hermetic in-memory database for the id-card / RFID domain tests.

    A StaticPool keeps one connection alive for the whole test so every
    session sees the same schema and rows. Tables are created from the ORM
    metadata, which is the same source of truth the Alembic migration mirrors.
    """
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    import app.models  # noqa: F401 — register every model on Base.metadata
    from app.models.base import Base

    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        from app.models.user import User

        # Generic tenant users for RFID assignment tests.
        for person_id, role in (
            ("s1", "student"), ("s2", "student"),
            ("f1", "faculty"), ("f2", "faculty"),
            ("w1", "watchman"),
        ):
            session.add(
                User(id=person_id, institution_id="mrcet", email=f"rfid-{person_id}@test.local",
                     role=role, name=person_id.upper(), auth_status="active", is_active=True)
            )
        await session.flush()
        yield session
    await engine.dispose()


@pytest.fixture(scope="session", autouse=True)
def cleanup_observability():
    """Ensure observability is shut down after the test session"""
    yield
    shutdown_observability()
