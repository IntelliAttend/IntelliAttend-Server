"""Authority-driven calendar administration for every declaration category.

Only authorised roles may author declarations; reads are open to authenticated
users so admins retain full view access, including exam declarations authored
by the exam cell. All writes are tenant-scoped and payloads are validated
against the category registry before persistence.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timekernel.engine import CalendarEngine
from app.core.timekernel.registry import (
    CATEGORIES,
    authority_for,
    validate_payload,
)
from app.models.calendar_declaration import CalendarDeclaration
from app.models.calendar_source import CalendarSource
from app.services.academic.calendar_day_task_service import CalendarDayTaskService
from app.services.academic.exam_session_service import ExamSessionService

REASON_CODES = frozenset(
    {
        "festival",
        "government",
        "exam",
        "event",
        "weather",
        "institutional",
        "local",
        "other",
    }
)
SCOPE_TYPES = frozenset({"institution", "campus", "department", "program", "section"})
HALF_DAY_PARTS = frozenset({"first", "second"})


class CalendarConflictError(ValueError):
    """A declaration overlaps another of the same category at the same scope."""


@dataclass(frozen=True)
class CalendarDeclarationInput:
    name: str
    start_date: date
    category_code: str = "holiday"
    end_date: date | None = None
    reason_code: str | None = None
    notes: str | None = None
    follows_day: int | None = None
    scope_type: str = "institution"
    scope_id: str | None = None
    is_half_day: bool = False
    half_day_part: str | None = None
    half_day_boundary_time: time | None = None
    payload: dict[str, Any] | None = None

    def validate(self) -> dict[str, Any]:
        spec = CATEGORIES.get(self.category_code)
        if spec is None:
            raise ValueError(f"category_code must be one of {sorted(CATEGORIES)}")
        if not self.name or not self.name.strip():
            raise ValueError("name must not be empty")
        if self.reason_code is not None and self.reason_code not in REASON_CODES:
            raise ValueError(f"reason_code must be one of {sorted(REASON_CODES)}")
        if self.scope_type not in SCOPE_TYPES:
            raise ValueError(f"scope_type must be one of {sorted(SCOPE_TYPES)}")
        if self.scope_type != "institution" and not self.scope_id:
            raise ValueError(f"scope_id is required for scope_type={self.scope_type}")
        if self.end_date is not None and self.end_date < self.start_date:
            raise ValueError("end_date must be on or after start_date")
        if self.follows_day is not None and not 1 <= self.follows_day <= 7:
            raise ValueError("follows_day must be an ISO weekday 1..7")
        if self.follows_day is not None and not spec.allows_follows_day:
            raise ValueError(f"follows_day is not valid for {self.category_code}")
        if self.is_half_day:
            if not spec.allows_half_day:
                raise ValueError(f"half day is not valid for {self.category_code}")
            if self.half_day_part not in HALF_DAY_PARTS:
                raise ValueError("half_day_part must be 'first' or 'second'")
            if self.half_day_boundary_time is None:
                raise ValueError("half_day_boundary_time is required for a half day")
        return validate_payload(self.category_code, self.payload)


def assert_authority(ctx: Any, category_code: str, scope_type: str, scope_id: str | None) -> None:
    """Category-specific authority. Reads are never gated by this function."""
    from app.core.rbac.permissions import Permission

    perms = getattr(ctx, "permissions", []) or []
    is_admin_level = Permission.CONFIG_UPDATE in perms
    # Permission-driven category authority (no role fallback).
    if is_admin_level:
        allowed = True
    elif category_code == "exam" and Permission.TIMETABLE_PUBLISH in perms:
        allowed = True
    elif category_code == "academic_plan" and Permission.CURRICULUM_UPDATE in perms:
        allowed = True
    else:
        allowed = False
    if not allowed:
        raise PermissionError("Insufficient permissions to declare calendar days")
    # Department-scoped callers (non-admin) may only declare for their own department.
    if not is_admin_level and scope_type == "department" and scope_id and scope_id != getattr(ctx, "department_id", None):
        raise PermissionError("May only declare department-scoped days for own department")


class CalendarAdminService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def serialize(row: CalendarDeclaration) -> dict[str, Any]:
        return {
            "id": row.id,
            "category_code": row.category_code,
            "kind": row.category_code,  # legacy alias
            "date": row.starts_on.isoformat(),
            "end_date": row.ends_on.isoformat() if row.ends_on else None,
            "name": row.name,
            "reason_code": row.reason_code,
            "notes": row.notes,
            "follows_day": row.follows_day,
            "scope_type": row.scope_type,
            "scope_id": row.scope_id,
            "is_half_day": bool(row.is_half_day),
            "half_day_part": row.half_day_part,
            "half_day_boundary_time": (
                row.half_day_boundary_time.strftime("%H:%M")
                if row.half_day_boundary_time
                else None
            ),
            "payload": row.payload or {},
            "status": row.status,
            "version_no": row.version_no,
            "source_module": row.source_module,
            "declared_by": row.authority_id,
            "declared_at": row.declared_at.isoformat() if row.declared_at else None,
        }

    async def list(
        self,
        tenant_id: str,
        year: int | None = None,
        from_date: date | None = None,
        to_date: date | None = None,
        category_code: str | None = None,
    ) -> list[dict[str, Any]]:
        stmt = select(CalendarDeclaration).where(
            CalendarDeclaration.institution_id == tenant_id
        )
        if year is not None:
            stmt = stmt.where(func.extract("year", CalendarDeclaration.starts_on) == year)
        if from_date is not None:
            stmt = stmt.where(CalendarDeclaration.starts_on >= from_date)
        if to_date is not None:
            stmt = stmt.where(CalendarDeclaration.starts_on <= to_date)
        if category_code is not None:
            stmt = stmt.where(CalendarDeclaration.category_code == category_code)
        rows = (
            await self.session.scalars(
                stmt.order_by(CalendarDeclaration.starts_on, CalendarDeclaration.id)
            )
        ).all()
        return [self.serialize(row) for row in rows]

    async def _find_overlap(
        self,
        tenant_id: str,
        decl: CalendarDeclarationInput,
        exclude_id: int | None = None,
    ) -> CalendarDeclaration | None:
        end = decl.end_date or decl.start_date
        stmt = select(CalendarDeclaration).where(
            CalendarDeclaration.institution_id == tenant_id,
            CalendarDeclaration.category_code == decl.category_code,
            CalendarDeclaration.scope_type == decl.scope_type,
            CalendarDeclaration.scope_id == decl.scope_id,
            CalendarDeclaration.starts_on <= end,
            func.coalesce(CalendarDeclaration.ends_on, CalendarDeclaration.starts_on)
            >= decl.start_date,
        )
        if exclude_id is not None:
            stmt = stmt.where(CalendarDeclaration.id != exclude_id)
        result = await self.session.scalars(stmt.limit(1))
        return result.first()

    def _apply(
        self, row: CalendarDeclaration, decl: CalendarDeclarationInput, payload: dict, declared_by: str
    ) -> None:
        spec = CATEGORIES[decl.category_code]
        row.category_code = decl.category_code
        row.name = decl.name
        row.starts_on = decl.start_date
        row.ends_on = decl.end_date
        row.scope_type = decl.scope_type
        row.scope_id = decl.scope_id
        row.is_half_day = decl.is_half_day
        row.half_day_part = decl.half_day_part
        row.half_day_boundary_time = decl.half_day_boundary_time
        row.follows_day = decl.follows_day
        row.reason_code = decl.reason_code
        row.notes = decl.notes
        row.payload = payload
        row.status = "published"
        row.source_module = spec.module
        row.authority_id = declared_by or None
        row.declared_at = datetime.now(UTC)

    async def create(
        self, tenant_id: str, decl: CalendarDeclarationInput, declared_by: str
    ) -> dict[str, Any]:
        payload = decl.validate()
        if await self._find_overlap(tenant_id, decl):
            raise CalendarConflictError(
                "A declaration of this category already overlaps these dates at this scope"
            )
        row = CalendarDeclaration(institution_id=tenant_id, version_no=1)
        self._apply(row, decl, payload, declared_by)
        self.session.add(row)
        await self.session.commit()
        await self.session.refresh(row)
        return self.serialize(row)

    async def update(
        self,
        tenant_id: str,
        day_id: int,
        decl: CalendarDeclarationInput,
        declared_by: str,
    ) -> dict[str, Any]:
        payload = decl.validate()
        row = await self.session.scalar(
            select(CalendarDeclaration).where(
                CalendarDeclaration.id == day_id,
                CalendarDeclaration.institution_id == tenant_id,
            )
        )
        if row is None:
            raise LookupError("Calendar declaration not found")
        if await self._find_overlap(tenant_id, decl, exclude_id=day_id):
            raise CalendarConflictError(
                "A declaration of this category already overlaps these dates at this scope"
            )
        self._apply(row, decl, payload, declared_by)
        row.version_no += 1
        await self.session.commit()
        await self.session.refresh(row)
        return self.serialize(row)

    async def day_profile(self, tenant_id: str, day: date) -> dict[str, Any]:
        """Resolved properties of one date for the admin day panel."""
        profile = await CalendarEngine(self.session).resolve_day(tenant_id, day)
        sources = await self.list_sources(tenant_id)
        source_map = {source["code"]: source for source in sources}
        day_tasks = await CalendarDayTaskService(self.session).list_for_date(tenant_id, day)
        exam_sessions = await ExamSessionService(self.session).list_for_date(tenant_id, day)
        declarations = [
            {
                "id": d.id,
                "category_code": d.category_code,
                "name": d.name,
                "impact": d.impact.value,
                "reason_code": d.reason_code,
                "scope_type": d.scope_type,
                "scope_id": d.scope_id,
                "payload": d.payload,
                "version_no": d.version_no,
            }
            for d in profile.declarations
        ]
        agenda: list[dict[str, Any]] = []
        for item in declarations:
            source = source_map.get(item["category_code"], {})
            agenda.append(
                {
                    "id": item["id"],
                    "origin": "declaration",
                    "source_code": item["category_code"],
                    "source_label": source.get("label", item["category_code"]),
                    "color": source.get("color", "#64748b"),
                    "title": item["name"],
                    "start_time": None,
                    "end_time": None,
                    "status": item["impact"],
                    "payload": item["payload"],
                }
            )
        for item in day_tasks:
            source = source_map.get("day_tasks", {})
            agenda.append(
                {
                    "id": item["id"],
                    "origin": "day_task",
                    "source_code": "day_tasks",
                    "source_label": source.get("label", "Day tasks"),
                    "color": source.get("color", "#0ea5e9"),
                    "title": item["title"],
                    "start_time": item["start_time"],
                    "end_time": item["end_time"],
                    "status": item["status"],
                    "payload": {"task_type": item["task_type"], "notes": item["notes"]},
                }
            )
        for item in exam_sessions:
            source = source_map.get("exam", {})
            agenda.append(
                {
                    "id": item["id"],
                    "origin": "exam_session",
                    "source_code": "exam",
                    "source_label": source.get("label", "Examination"),
                    "color": source.get("color", "#6366f1"),
                    "title": item["exam_name"],
                    "start_time": item["start_time"],
                    "end_time": item["end_time"],
                    "status": item["status"],
                    "payload": {
                        "series": item["series"],
                        "session_label": item["session_label"],
                        "syllabus": item["syllabus"],
                        "course_code": item["course_code"],
                        "seating_start_time": item["seating_start_time"],
                        "seating_end_time": item["seating_end_time"],
                        "room_id": item["room_id"],
                    },
                }
            )
        agenda.sort(key=lambda item: (item["start_time"] is None, item["start_time"] or "", str(item["id"])))
        return {
            "date": profile.date.isoformat(),
            "teaching_state": profile.teaching_state,
            "is_teaching_day": profile.is_teaching_day,
            "weekday": profile.timetable_weekday,
            "timetable_date": profile.timetable_date.isoformat(),
            "teaching_window_start": profile.teaching_window_start,
            "teaching_window_end": profile.teaching_window_end,
            "working_days": list(profile.working_days),
            "grid_id": profile.grid_id,
            "follows_weekday": profile.follows_weekday,
            "declarations": declarations,
            "day_tasks": day_tasks,
            "exam_sessions": exam_sessions,
            "sources": sources,
            "agenda": agenda,
        }

    async def get(self, tenant_id: str, day_id: int) -> dict[str, Any] | None:
        row = await self.session.scalar(
            select(CalendarDeclaration).where(
                CalendarDeclaration.id == day_id,
                CalendarDeclaration.institution_id == tenant_id,
            )
        )
        return self.serialize(row) if row else None

    async def delete(self, tenant_id: str, day_id: int) -> bool:
        row = await self.session.scalar(
            select(CalendarDeclaration).where(
                CalendarDeclaration.id == day_id,
                CalendarDeclaration.institution_id == tenant_id,
            )
        )
        if row is None:
            return False
        await self.session.delete(row)
        await self.session.commit()
        return True

    @staticmethod
    def serialize_source(row: CalendarSource) -> dict[str, Any]:
        return {
            "id": row.id,
            "code": row.code,
            "label": row.label,
            "color": row.color,
            "module": row.module,
            "authority_roles": list(row.authority_roles or []),
            "visible_by_default": bool(row.visible_by_default),
            "is_active": bool(row.is_active),
        }

    async def list_sources(self, tenant_id: str) -> list[dict[str, Any]]:
        rows = (
            await self.session.scalars(
                select(CalendarSource)
                .where(CalendarSource.institution_id == tenant_id)
                .order_by(CalendarSource.code)
            )
        ).all()
        return [self.serialize_source(row) for row in rows]

    async def update_source(
        self,
        tenant_id: str,
        code: str,
        *,
        color: str | None = None,
        visible_by_default: bool | None = None,
        is_active: bool | None = None,
    ) -> dict[str, Any]:
        row = await self.session.scalar(
            select(CalendarSource).where(
                CalendarSource.institution_id == tenant_id,
                CalendarSource.code == code,
            )
        )
        if row is None:
            raise LookupError("Calendar source not found")
        if color is not None:
            if not color.startswith("#"):
                raise ValueError("colour must start with #")
            row.color = color
        if visible_by_default is not None:
            row.visible_by_default = visible_by_default
        if is_active is not None:
            row.is_active = is_active
        await self.session.commit()
        await self.session.refresh(row)
        return self.serialize_source(row)
