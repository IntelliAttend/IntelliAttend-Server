"""Period grid service — scoped CRUD, validation, publish."""

import logging
from datetime import time

from sqlalchemy import select

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.models.period_grid import Period, PeriodGrid, TimePattern

logger = logging.getLogger(__name__)


class PeriodGridService:
    @staticmethod
    async def list_grids(institution_id: str) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            res = await session.execute(
                select(PeriodGrid).where(PeriodGrid.institution_id == institution_id).order_by(PeriodGrid.code)
            )
            grids = res.scalars().all()
            out = []
            for g in grids:
                periods = await PeriodGridService.list_periods(session, g.id)
                out.append(
                    {
                        "id": g.id,
                        "code": g.code,
                        "name": g.name,
                        "scope_type": g.scope_type,
                        "scope_id": g.scope_id,
                        "is_default": g.is_default,
                        "source": g.source,
                        "periods": [
                            {
                                "id": p.id,
                                "period_number": p.period_number,
                                "label": p.label,
                                "start": p.start_time.strftime("%H:%M"),
                                "end": p.end_time.strftime("%H:%M"),
                                "kind": p.kind,
                                "sort_order": p.sort_order,
                            }
                            for p in periods
                        ],
                    }
                )
            return out

    @staticmethod
    async def get_grid(session, grid_id: str) -> PeriodGrid | None:
        return await session.get(PeriodGrid, grid_id)

    @staticmethod
    async def list_periods(session, grid_id: str) -> list[Period]:
        res = await session.execute(
            select(Period).where(Period.grid_id == grid_id).order_by(Period.sort_order, Period.start_time)
        )
        return list(res.scalars().all())

    @staticmethod
    def validate_periods(periods: list[dict]) -> list[str]:
        errors = []
        sorted_p = sorted(periods, key=lambda p: p["start"])
        for p in sorted_p:
            if p["start"] >= p["end"]:
                errors.append(f"{p.get('label','?')}: start must be before end")
        for i in range(1, len(sorted_p)):
            if sorted_p[i]["start"] < sorted_p[i - 1]["end"]:
                errors.append(f"Overlap: {sorted_p[i-1].get('label')} and {sorted_p[i].get('label')}")
        return errors

    @staticmethod
    async def create_grid(institution_id: str, code: str, name: str, scope_type: str = "institution", scope_id: str | None = None, is_default: bool = False, periods: list[dict] | None = None) -> str:
        import uuid

        factory = get_session_factory()
        async with factory() as session:
            gid = f"pg_{uuid.uuid4().hex[:12]}"
            grid = PeriodGrid(
                id=gid,
                institution_id=institution_id,
                code=code,
                name=name,
                scope_type=scope_type,
                scope_id=scope_id,
                is_default=is_default,
                source="configured",
            )
            session.add(grid)
            await session.flush()
            if periods:
                errs = PeriodGridService.validate_periods(periods)
                if errs:
                    raise ValueError("; ".join(errs))
                for p in periods:
                    session.add(
                        Period(
                            grid_id=gid,
                            period_number=p["period_number"],
                            label=p["label"],
                            start_time=time.fromisoformat(p["start"]),
                            end_time=time.fromisoformat(p["end"]),
                            kind=p.get("kind", "class"),
                            sort_order=p.get("sort_order", p["period_number"]),
                        )
                    )
            await session.commit()
            return gid

    @staticmethod
    async def update_periods(grid_id: str, periods: list[dict]) -> None:
        factory = get_session_factory()
        async with factory() as session:
            grid = await session.get(PeriodGrid, grid_id)
            if not grid:
                raise ValueError("Grid not found")
            errs = PeriodGridService.validate_periods(periods)
            if errs:
                raise ValueError("; ".join(errs))
            # delete existing periods
            existing = await session.execute(select(Period).where(Period.grid_id == grid_id))
            for p in existing.scalars().all():
                await session.delete(p)
            await session.flush()
            for p in periods:
                session.add(
                    Period(
                        grid_id=grid_id,
                        period_number=p["period_number"],
                        label=p["label"],
                        start_time=time.fromisoformat(p["start"]),
                        end_time=time.fromisoformat(p["end"]),
                        kind=p.get("kind", "class"),
                        sort_order=p.get("sort_order", p["period_number"]),
                    )
                )
            await session.commit()