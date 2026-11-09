"""Platform identity is separate from school identity.

- `platform_admins` has no `institution_id` column (structural separation)
- a school `users` row with role `super_admin` is NOT a platform identity
- the resolver returns None for missing/suspended rows (fail closed)
"""

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.tenancy.platform_auth import resolve_platform_admin


def test_platform_admins_table_has_no_institution_column():
    from app.models.platform_admin import PlatformAdmin

    cols = [c.name for c in PlatformAdmin.__table__.columns]
    assert "institution_id" not in cols
    assert "firebase_uid" in cols and "email" in cols


def test_school_users_table_cannot_contain_platform_admins():
    """`users` stays a tenant table: institution_id required for live rows."""
    from app.models.user import User

    cols = [c.name for c in User.__table__.columns]
    assert "institution_id" in cols


async def test_resolve_platform_admin_happy_and_missing():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    from app.core.database import get_session_factory
    from app.models.base import Base
    from app.models.platform_admin import PlatformAdmin

    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    import app.core.database as dbmod

    original = dbmod.get_session_factory
    dbmod.get_session_factory = lambda: factory  # type: ignore[assignment]
    try:
        async with factory() as session:
            session.add(PlatformAdmin(id="pa_1", email="ops@x.com", firebase_uid="uid_1", name="Ops", status="active"))
            session.add(PlatformAdmin(id="pa_2", email="old@x.com", firebase_uid="uid_2", name="Old", status="suspended"))
            await session.commit()
        assert (await resolve_platform_admin("uid_1")).email == "ops@x.com"
        assert await resolve_platform_admin("uid_2") is None  # suspended
        assert await resolve_platform_admin("uid_ghost") is None  # missing
    finally:
        dbmod.get_session_factory = original  # type: ignore[assignment]
