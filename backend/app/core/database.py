"""
PostgreSQL Database Engine — Async SQLAlchemy
"""

import logging
from collections.abc import AsyncGenerator
from urllib.parse import urlparse

from sqlalchemy import MetaData, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import PRODUCTION_ENVIRONMENTS, settings

logger = logging.getLogger(__name__)

# Naming convention for constraints (required by Alembic)
convention = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

metadata = MetaData(naming_convention=convention)

# The tenant session variables must be set on every transaction, on every
# path that opens a session - not only on the FastAPI dependency path.
# See app/core/tenant_session.py for why.
from app.core.tenancy.context import set_tenant_context  # noqa: E402
from app.core.tenant_session import install_tenant_session_hooks  # noqa: E402

install_tenant_session_hooks()

_engine = None
_async_session_factory = None


def assert_runtime_db_role() -> None:
    """Fail closed in production if the app would connect as the table owner.

    RLS is the backstop only when the application uses the non-owner,
    NOBYPASSRLS role created by migration 0066. Local/dev and SQLite tests
    are unaffected; production must be cut over explicitly.
    """
    if settings.ENVIRONMENT.strip().lower() not in PRODUCTION_ENVIRONMENTS:
        return
    if settings.DATABASE_URL.startswith("sqlite"):
        return
    user = urlparse(settings.DATABASE_URL).username
    if user != "intelliattend_app":
        raise RuntimeError(
            "RLS_RUNTIME_ROLE_REQUIRED: production DATABASE_URL must use "
            f"intelliattend_app (non-owner, NOBYPASSRLS), not {user!r}"
        )


def get_engine():
    """Lazy async engine initialization."""
    global _engine
    if _engine is None:
        assert_runtime_db_role()
        # SQLite (local/test environments) rejects PostgreSQL pool kwargs —
        # its aiosqlite dialect uses a thread-local pool without tuning knobs.
        is_sqlite = settings.DATABASE_URL.startswith("sqlite")
        _engine = create_async_engine(
            settings.DATABASE_URL,
            echo=False,
            **(
                {}
                if is_sqlite
                else {
                    "pool_size": 10,
                    "max_overflow": 10,
                    "pool_pre_ping": True,
                    "pool_timeout": 30,
                }
            ),
        )
    return _engine


def get_session_factory():
    """Lazy session factory initialization."""
    global _async_session_factory
    if _async_session_factory is None:
        _async_session_factory = async_sessionmaker(
            get_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
        )
    return _async_session_factory


async def bind_session_tenant(
    session: AsyncSession, institution_id: str | None
) -> None:
    """Bind the current context to one tenant for institution-scoped RLS.

    Historical API kept for the device/websocket paths (RFID readers,
    transport devices, websocket subscriptions) that learn their tenant
    from a row rather than a user token. It does NOT write the RLS
    variable itself — `app/core/tenant_session.py` is the single writer:
    it installs an `after_begin` hook that reads the tenant context and
    binds every transaction. Setting the context here is therefore the
    sanctioned way to bind; any direct `set_config` outside that module
    fails the tenant-writer architecture gate.
    """
    if not institution_id:
        return
    from app.core.tenancy.context import TenantContext, get_tenant_context
    from app.core.tenancy.errors import TenantMismatchError

    current = get_tenant_context()
    if current is not None and str(current.tenant_id) != str(institution_id):
        raise TenantMismatchError(
            f"Context is bound to {current.tenant_id!r}; refusing to rebind to {institution_id!r}."
        )
    if current is None:
        set_tenant_context(TenantContext(tenant_id=str(institution_id)))
    # Session-scoped marker for callers/tests that read it back; the RLS
    # variable itself is written only by the tenant_session hook.
    session.info["tenant_id"] = str(institution_id)


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """Dependency: get a database session bound to the request tenant.

    The tenant reaches PostgreSQL through the session hook, not through
    this function: `app/core/tenant_session.py` installs an `after_begin`
    hook on the async session class, so EVERY transaction carries
    `app.current_institution_id` — including the hundreds of places that
    build their own session through `get_session_factory()` and never
    come through this dependency.

    This function used to set the variable itself, with
    `SET LOCAL app.current_institution_id = :inst`. PostgreSQL's `SET` is a
    utility statement and does NOT accept bind parameters, so that is a
    syntax error; the error aborted the transaction, and every later
    statement in it failed with "current transaction is aborted". The
    exception was swallowed at DEBUG level, and SQLite — which the unit
    suite runs on, and which has no session variables — never executed the
    statement at all, so nothing noticed.
    """
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
        finally:
            await session.close()


async def init_db() -> None:
    """Initialize the database engine."""
    engine = get_engine()
    try:
        async with engine.connect() as conn:
            await conn.run_sync(lambda sync_conn: None)
        logger.info("✅ PostgreSQL engine initialized: %s", settings.DATABASE_URL)
    except Exception as e:
        logger.error("❌ Failed to initialize PostgreSQL: %s", e)
        raise


async def close_db() -> None:
    """Dispose of the database engine."""
    global _engine
    if _engine is not None:
        await _engine.dispose()
        _engine = None
    logger.info("PostgreSQL engine disposed")


# Alias for dependency injection compatibility
get_db = get_session
