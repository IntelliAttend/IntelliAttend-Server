"""Planning grid service — the blueprint layer of the ICOP planning core.

Mirrors the role `slot_definitions` plays for legacy timetables, but uses the
canonical `period_grids` / `periods` tables from the time kernel. Grids are
named, scoped and immutable-in-publication; periods are the rows of the grid.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.period_grid import Period, PeriodGrid


class PlanningGridError(ValueError):
    """Invalid planning grid data."""


@dataclass(frozen=True)
class GridInput:
    code: str
    name: str
    scope_type: str = "institution"
    scope_id: str | None = None
    is_default: bool = False

    def validate(self) -> None:
        if not self.code or not self.code.strip():
            raise PlanningGridError("code must not be empty")
        if not self.name or not self.name.strip():
            raise PlanningGridError("name must not be empty")
        if self.scope_type not in ("institution", "campus", "department", "program"):
            raise PlanningGridError("invalid scope_type")
        if self.scope_type != "institution" and not self.scope_id:
            raise PlanningGridError("scope_id is required for this scope")


@dataclass(frozen=True)
class PeriodInput:
    period_number: int
    label: str
    start_time: time
    end_time: time
    kind: str = "class"
    sort_order: int = 0

    def validate(self) -> None:
        if self.period_number < 0:
            raise PlanningGridError("period_number cannot be negative")
        if not self.label or not self.label.strip():
            raise PlanningGridError("label must not be empty")
        if self.end_time <= self.start_time:
            raise PlanningGridError("end_time must be after start_time")
        if self.kind not in ("class", "break", "lab"):
            raise PlanningGridError("kind must be class / break / lab")


class PlanningGridService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def serialize_grid(row: PeriodGrid, periods: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        return {
            "id": row.id,
            "code": row.code,
            "name": row.name,
            "scope_type": row.scope_type,
            "scope_id": row.scope_id,
            "is_default": bool(row.is_default),
            "source": row.source,
            "periods": periods or [],
        }

    @staticmethod
    def serialize_period(row: Period) -> dict[str, Any]:
        return {
            "id": row.id,
            "grid_id": row.grid_id,
            "period_number": row.period_number,
            "label": row.label,
            "start_time": row.start_time.strftime("%H:%M"),
            "end_time": row.end_time.strftime("%H:%M"),
            "kind": row.kind,
            "sort_order": row.sort_order,
        }

    async def list_grids(self, tenant_id: str) -> list[dict[str, Any]]:
        grids = (
            await self.session.scalars(
                select(PeriodGrid)
                .where(PeriodGrid.institution_id == tenant_id)
                .order_by(PeriodGrid.scope_type, PeriodGrid.code)
            )
        ).all()
        result: list[dict[str, Any]] = []
        for grid in grids:
            periods = (
                await self.session.scalars(
                    select(Period)
                    .join(PeriodGrid, Period.grid_id == PeriodGrid.id)
                    .where(
                        Period.grid_id == grid.id,
                        PeriodGrid.institution_id == tenant_id,
                    )
                    .order_by(Period.sort_order, Period.period_number)
                )
            ).all()
            result.append(
                self.serialize_grid(grid, [self.serialize_period(p) for p in periods])
            )
        return result

    async def _clear_other_defaults(self, tenant_id: str, except_id: str | None = None) -> None:
        stmt = select(PeriodGrid).where(
            PeriodGrid.institution_id == tenant_id,
            PeriodGrid.is_default.is_(True),
        )
        if except_id:
            stmt = stmt.where(PeriodGrid.id != except_id)
        for other in (await self.session.scalars(stmt)).all():
            other.is_default = False

    async def create_grid(self, tenant_id: str, data: GridInput) -> dict[str, Any]:
        data.validate()
        if data.is_default:
            await self._clear_other_defaults(tenant_id)
        row = PeriodGrid(
            id=f"{tenant_id}:{data.code}",
            institution_id=tenant_id,
            code=data.code.strip(),
            name=data.name.strip(),
            scope_type=data.scope_type,
            scope_id=data.scope_id,
            is_default=data.is_default,
            source="configured",
        )
        self.session.add(row)
        await self.session.commit()
        await self.session.refresh(row)
        return self.serialize_grid(row)

    async def update_grid(self, tenant_id: str, grid_id: str, data: GridInput) -> dict[str, Any]:
        data.validate()
        row = await self._get_grid(tenant_id, grid_id)
        if row is None:
            raise LookupError("Planning grid not found")
        if data.is_default:
            await self._clear_other_defaults(tenant_id, except_id=grid_id)
        row.name = data.name.strip()
        row.scope_type = data.scope_type
        row.scope_id = data.scope_id
        row.is_default = data.is_default
        row.source = "configured"
        await self.session.commit()
        await self.session.refresh(row)
        return self.serialize_grid(row)

    async def _get_grid(self, tenant_id: str, grid_id: str) -> PeriodGrid | None:
        return await self.session.scalar(
            select(PeriodGrid).where(
                PeriodGrid.id == grid_id,
                PeriodGrid.institution_id == tenant_id,
            )
        )

    async def create_period(self, tenant_id: str, grid_id: str, data: PeriodInput) -> dict[str, Any]:
        data.validate()
        if await self._get_grid(tenant_id, grid_id) is None:
            raise LookupError("Planning grid not found")
        row = Period(
            grid_id=grid_id,
            period_number=data.period_number,
            label=data.label.strip(),
            start_time=data.start_time,
            end_time=data.end_time,
            kind=data.kind,
            sort_order=data.sort_order,
        )
        self.session.add(row)
        await self.session.commit()
        await self.session.refresh(row)
        return self.serialize_period(row)

    async def update_period(
        self, tenant_id: str, grid_id: str, period_id: int, data: PeriodInput
    ) -> dict[str, Any]:
        data.validate()
        if await self._get_grid(tenant_id, grid_id) is None:
            raise LookupError("Planning grid not found")
        row = await self.session.scalar(
            select(Period)
            .join(PeriodGrid, Period.grid_id == PeriodGrid.id)
            .where(
                Period.id == period_id,
                Period.grid_id == grid_id,
                PeriodGrid.institution_id == tenant_id,
            )
        )
        if row is None:
            raise LookupError("Planning period not found")
        row.period_number = data.period_number
        row.label = data.label.strip()
        row.start_time = data.start_time
        row.end_time = data.end_time
        row.kind = data.kind
        row.sort_order = data.sort_order
        await self.session.commit()
        await self.session.refresh(row)
        return self.serialize_period(row)

    async def delete_period(self, tenant_id: str, grid_id: str, period_id: int) -> bool:
        if await self._get_grid(tenant_id, grid_id) is None:
            raise LookupError("Planning grid not found")
        row = await self.session.scalar(
            select(Period)
            .join(PeriodGrid, Period.grid_id == PeriodGrid.id)
            .where(
                Period.id == period_id,
                Period.grid_id == grid_id,
                PeriodGrid.institution_id == tenant_id,
            )
        )
        if row is None:
            return False
        await self.session.delete(row)
        await self.session.commit()
        return True
