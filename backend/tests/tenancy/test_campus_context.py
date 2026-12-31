"""Branch/campus context filtering (X-Campus-ID).

When a request carries an active campus, ORM reads of campus-aware tables
are filtered to it and new rows inherit it. Without a campus the behaviour
is institution-wide, unchanged.

  python -m pytest tests/tenancy/test_campus_context.py
"""

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.tenancy.context import (
    TenantContext,
    clear_tenant_context,
    set_tenant_context,
)
from app.models.base import Base
from app.models.department import Room

TENANT = "tenant-a"


@pytest.fixture
async def session():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with AsyncSession(engine, expire_on_commit=False) as s:
        yield s
    await engine.dispose()
    clear_tenant_context()


async def test_campus_scoped_reads_and_write_stamp(session):
    set_tenant_context(TenantContext(tenant_id=TENANT))
    session.add_all(
        [
            Room(id="r1", institution_id=TENANT, room_number="101", building="A", campus_id="c1"),
            Room(id="r2", institution_id=TENANT, room_number="102", building="A", campus_id="c2"),
            Room(id="r3", institution_id=TENANT, room_number="103", building="A", campus_id=None),
        ]
    )
    await session.commit()

    # No campus on the context: institution-wide read, unchanged.
    clear_tenant_context()
    set_tenant_context(TenantContext(tenant_id=TENANT))
    assert (await session.execute(select(Room.id))).scalars().all() == ["r1", "r2", "r3"]

    # Campus on the context: only that campus's rows, column and entity reads.
    set_tenant_context(TenantContext(tenant_id=TENANT, campus_id="c1"))
    assert (await session.execute(select(Room.id))).scalars().all() == ["r1"]
    assert [r.id for r in (await session.execute(select(Room))).scalars().all()] == ["r1"]

    # A new row without campus_id inherits the active campus.
    session.add(Room(id="r4", institution_id=TENANT, room_number="104", building="A"))
    await session.commit()
    assert (await session.get(Room, "r4")).campus_id == "c1"


async def test_branch_scoped_user_without_selection_is_filtered_to_assigned(session):
    set_tenant_context(TenantContext(tenant_id=TENANT))
    session.add_all(
        [
            Room(id="a1", institution_id=TENANT, room_number="1", building="A", campus_id="c1"),
            Room(id="a2", institution_id=TENANT, room_number="2", building="A", campus_id="c2"),
        ]
    )
    await session.commit()
    # No campus_id selected, but accessible set = {c1}: still filtered to c1.
    set_tenant_context(
        TenantContext(tenant_id=TENANT, accessible_campus_ids=frozenset({"c1"}))
    )
    assert (await session.execute(select(Room.id))).scalars().all() == ["a1"]
    # Empty allow-list fails closed: nothing is visible.
    set_tenant_context(
        TenantContext(tenant_id=TENANT, accessible_campus_ids=frozenset())
    )
    assert (await session.execute(select(Room.id))).scalars().all() == []


async def test_accessible_campuses_admin_all_others_assigned(session):
    from app.core.tenancy.campus_scope import resolve_accessible_campuses
    from app.models.campus import Campus
    from app.models.institution_role import UserRole
    from app.models.user_campus import UserCampus

    session.add_all(
        [
            Campus(id="c1", institution_id=TENANT, code="C1", name="C1"),
            Campus(id="c2", institution_id=TENANT, code="C2", name="C2"),
            UserRole(id="ur_admin", institution_id=TENANT, user_id="admin1", role_key="admin"),
            UserRole(
                id="ur_clerk",
                institution_id=TENANT,
                user_id="clerk1",
                role_key="admission_clerk",
            ),
            UserCampus(user_id="clerk1", campus_id="c1", institution_id=TENANT),
        ]
    )
    await session.commit()
    set_tenant_context(TenantContext(tenant_id=TENANT))
    assert (
        await resolve_accessible_campuses(
            session, institution_id=TENANT, user_id="admin1", role="admin"
        )
        is None
    )
    assert await resolve_accessible_campuses(
        session, institution_id=TENANT, user_id="clerk1", role="faculty"
    ) == frozenset({"c1"})
    assert await resolve_accessible_campuses(
        session, institution_id=TENANT, user_id="clerk2", role="admission_clerk"
    ) == frozenset()
