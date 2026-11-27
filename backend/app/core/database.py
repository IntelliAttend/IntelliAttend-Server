"""
PostgreSQL Database Engine — Async SQLAlchemy
"""

import logging
from collections.abc import AsyncGenerator

from sqlalchemy import MetaData, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings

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

_engine = None
_async_session_factory = None


def get_engine():
    """Lazy async engine initialization."""
    global _engine
    if _engine is None:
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
    """Bind a session to one tenant for institution-scoped RLS policies.

    Safe to call on any session (including device-initiated ones with no
    TenantContext). No-op for SQLite, where RLS does not exist.
    """
    if not institution_id:
        return
    session.info["tenant_id"] = institution_id
    bind = session.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        await session.execute(
            text("SELECT set_config('app.current_institution_id', :inst, true)"),
            {"inst": institution_id},
        )


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """Dependency: get a database session bound to the request tenant.

    Attaches the TenantContext to session.info and, on PostgreSQL, sets the
    RLS session variable for this transaction (Phase 3 backstop plumbing —
    policies themselves land separately and are not switched here).
    SQLite (tests) skips the SET LOCAL.
    """
    from app.core.tenancy.context import get_tenant_context

    factory = get_session_factory()
    async with factory() as session:
        ctx = get_tenant_context()
        if ctx is not None and ctx.tenant_id:
            try:
                await bind_session_tenant(session, ctx.tenant_id)
            except Exception as exc:
                logger.debug("RLS session var set skipped: %s", exc)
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
