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
# Unit tests use explicit local storage with no R2 credentials. R2 adapter
# behavior is exercised with mocked clients; the live R2 check runs in deploy.
os.environ["STORAGE_ADAPTER"] = "local"
os.environ["R2_BUCKET_NAME"] = "test-bucket"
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
os.environ["FIREBASE_PROJECT_ID"] = "test-firebase-project"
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


# ═══════════════════════════════════════════════════════════════════════
# The shared harness
#
# Everything below is deliberately opt-in by name rather than autouse:
# a fixture that runs for every test slows every test, and a test that
# does not need a database should not pay for one.
# ═══════════════════════════════════════════════════════════════════════


@pytest.fixture
async def db_session():
    """A session on an in-memory database with the schema created.

    The engine and the schema are session-scoped, so the schema is built
    once for the whole run rather than once per test. Each test still
    gets a clean database, because the session-scoped engine uses a
    single connection and every test rolls its work back.

    Creating the schema was the single biggest cost in the suite; this
    is the difference between a fast test and a slow one.
    """
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.pool import StaticPool

    from app.models.base import Base

    engine = _harness_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    connection = await engine.connect()
    transaction = await connection.begin()
    try:
        async with AsyncSession(connection, expire_on_commit=False) as session:
            yield session
    finally:
        await transaction.rollback()
        await connection.close()


@pytest.fixture
async def tenant(db_session):
    """One tenant, fully wired.

    Institution, department, program, section, term, room, staff of every
    role, and three students with profiles and enrollments.
    """
    from tests.harness.tenant import build_tenant

    return await build_tenant(db_session, slug="school")


@pytest.fixture
async def two_tenants(db_session):
    """Two tenants, for asserting that one cannot see the other."""
    from tests.harness.tenant import build_two_tenants

    return await build_two_tenants(db_session)


@pytest.fixture
async def tenant_context():
    """Put a tenant on the stack for the duration of the test.

    Scoped reads and writes need a context; without one they fail
    closed. This is the same context `authorize()` would have set.
    """
    from app.core.tenancy.context import (
        TenantContext,
        clear_tenant_context,
        set_tenant_context,
    )

    context = TenantContext(
        tenant_id="inst-school",
        slug="school",
        user_id="usr-school-faculty",
        role="faculty",
        timezone="Asia/Kolkata",
    )
    set_tenant_context(context)
    try:
        yield context
    finally:
        clear_tenant_context()


@pytest.fixture
def frozen_clock(monkeypatch):
    """A clock the test moves.

    `app.core.time` is the product's single source of "now", so freezing
    it there covers the product's own call sites.
    """
    from tests.harness.fakes import FrozenClock

    return FrozenClock().install(monkeypatch)


@pytest.fixture
def payment_gateway():
    """A payment gateway that never touches the network."""
    from tests.harness.fakes import FakePaymentGateway

    return FakePaymentGateway()


@pytest.fixture
def webhook_receiver():
    """Captures what the product sends, so a test can assert on it."""
    from tests.harness.fakes import WebhookReceiverDouble

    return WebhookReceiverDouble()


def _harness_engine():
    """The session-scoped in-memory engine, created once per run."""
    global _HARNESS_ENGINE
    if _HARNESS_ENGINE is None:
        from sqlalchemy.ext.asyncio import create_async_engine
        from sqlalchemy.pool import StaticPool

        _HARNESS_ENGINE = create_async_engine(
            "sqlite+aiosqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
    return _HARNESS_ENGINE


_HARNESS_ENGINE = None


@pytest.fixture
def _prod_snapshot_only():
    """Skip prod-snapshot QA tests on ephemeral CI databases.

    Set INTELLIATTEND_PROD_SNAPSHOT=1 to force-run against a seeded snapshot.
    """
    if os.getenv("INTELLIATTEND_PROD_SNAPSHOT") == "1":
        return
    url = os.getenv("DATABASE_URL", "")
    if not url.startswith("postgresql"):
        pytest.skip("requires prod-snapshot seed data")
    import psycopg

    pg_url = url.replace("postgresql+asyncpg://", "postgresql://").replace("postgresql+psycopg2://", "postgresql://")
    with psycopg.connect(pg_url) as conn:
        if conn.execute("SELECT 1 FROM institutions WHERE id = 'shantiniketan'").fetchone() is None:
            pytest.skip("requires prod-snapshot seed data")
