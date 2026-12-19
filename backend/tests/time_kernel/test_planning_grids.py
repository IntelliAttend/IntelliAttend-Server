"""Planning grid tests — the blueprint layer of ICOP."""

from __future__ import annotations

from datetime import time

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.base import Base
from app.models.institution import Institution
from app.models.period_grid import Period, PeriodGrid
from app.services.planning.grid_service import (
    GridInput,
    PeriodInput,
    PlanningGridError,
    PlanningGridService,
)


@pytest.fixture
async def grid_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(
            Base.metadata.create_all,
            tables=[Institution.__table__, PeriodGrid.__table__, Period.__table__],
        )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(Institution(id="mrcet", name="MRCET", slug="mrcet", timezone="Asia/Kolkata"))
        session.add(Institution(id="west", name="West", slug="west", timezone="America/New_York"))
        await session.commit()
        yield session
    await engine.dispose()


def period(number: int, start: str, end: str, label: str | None = None) -> PeriodInput:
    return PeriodInput(
        period_number=number,
        label=label or f"P{number}",
        start_time=time.fromisoformat(start),
        end_time=time.fromisoformat(end),
        sort_order=number,
    )


async def test_grid_and_period_crud_with_periods_in_list(grid_db):
    service = PlanningGridService(grid_db)
    grid = await service.create_grid(
        "mrcet", GridInput(code="exam_grid", name="Examination grid", is_default=True)
    )
    assert grid["code"] == "exam_grid"

    first = await service.create_period("mrcet", grid["id"], period(1, "09:00", "12:00", "FN"))
    await service.create_period("mrcet", grid["id"], period(2, "14:00", "17:00", "AN"))

    grids = await service.list_grids("mrcet")
    assert len(grids) == 1
    assert [p["label"] for p in grids[0]["periods"]] == ["FN", "AN"]

    updated = await service.update_period(
        "mrcet", grid["id"], first["id"], period(1, "09:30", "12:00", "FN revised")
    )
    assert updated["label"] == "FN revised"
    assert await service.delete_period("mrcet", grid["id"], first["id"]) is True


async def test_grid_tenant_isolation(grid_db):
    service = PlanningGridService(grid_db)
    grid = await service.create_grid("mrcet", GridInput(code="default", name="Default"))
    assert await service.list_grids("west") == []
    with pytest.raises(LookupError):
        await service.create_period("west", grid["id"], period(1, "09:00", "10:00"))


@pytest.mark.parametrize(
    "bad",
    [
        {"code": ""},
        {"name": ""},
        {"scope_type": "unknown"},
        {"scope_type": "department"},
    ],
)
def test_grid_validation(bad):
    values = {"code": "g", "name": "Grid", "scope_type": "institution"}
    values.update(bad)
    with pytest.raises(PlanningGridError):
        GridInput(**values).validate()


@pytest.mark.parametrize(
    "bad",
    [
        {"period_number": -1},
        {"label": ""},
        {"kind": "holiday"},
    ],
)
def test_period_validation(bad):
    values = {
        "period_number": 1,
        "label": "P1",
        "start_time": time(9, 0),
        "end_time": time(10, 0),
    }
    values.update(bad)
    with pytest.raises(PlanningGridError):
        PeriodInput(**values).validate()
