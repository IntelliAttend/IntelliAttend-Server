import os, uuid
from sqlalchemy import text, event
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

import pytest

pytestmark = pytest.mark.usefixtures("_prod_snapshot_only")


@pytest.mark.skipif(not os.environ.get("DATABASE_URL", "").startswith("postgresql"), reason="requires migrated PostgreSQL")
@pytest.mark.asyncio
async def test_measure():
    url = os.environ["DATABASE_URL"]
    engine = create_async_engine(url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        if url.startswith('postgresql'):
            await session.execute(text("SET app.current_platform = 'true'"))
            await session.execute(text("SET app.current_institution_id = 'shantiniketan'"))
        from app.models.institution_role import UserRole
        # add 4 more roles to admin user (5 total) in a nested transaction
        extra = []
        for rk in ["principal","hod","faculty","accountant"]:
            ur = UserRole(id=f"ur_measure_{rk}", institution_id="shantiniketan", user_id="usr_7ff33b9bf3694bc68ebc", role_key=rk)
            session.add(ur)
            extra.append(ur)
        await session.flush()

        from app.core.tenancy.access import resolve_access
        counts = {"n": 0}
        def before(*a, **k):
            counts["n"] += 1
        event.listen(engine.sync_engine, "before_cursor_execute", before)
        counts["n"] = 0
        await resolve_access(user_id="usr_7ff33b9bf3694bc68ebc", role="admin", institution_id="shantiniketan", modules=frozenset({"accounts"}), session=session)
        print("QUERY_COUNT_5ROLES", counts["n"])
        event.remove(engine.sync_engine, "before_cursor_execute", before)

        # rollback extra rows
        await session.rollback()
    await engine.dispose()
