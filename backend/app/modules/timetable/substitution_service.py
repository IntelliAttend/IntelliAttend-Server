"""Faculty substitution on top of the versioned timetable.

A leave request is approved independently. An admin or HOD then previews the
affected periods and assigns a substitute. Each affected entry/date becomes a
``timetable_entry_overrides`` row, so the existing resolver delivers it to the
board with no new read path.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select

from app.core.database import get_session_factory
from app.core.tenancy.audit import record_tenant_audit
from app.core.tenancy.repository import scope_select
from app.models.leave_request import LeaveRequest
from app.models.timetable_version import (
    TimetableEntry,
    TimetableEntryOverride,
    TimetableVersion,
)
from app.modules.timetable.resolver import TimetableResolver

logger = logging.getLogger(__name__)

_MAX_DAYS = 60


class SubstitutionError(ValueError):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def _dates(start: date, end: date) -> list[date]:
    days = (end - start).days + 1
    if days < 0:
        return []
    if days > _MAX_DAYS:
        raise SubstitutionError(
            "RANGE_TOO_LARGE", f"Leave range is limited to {_MAX_DAYS} days"
        )
    return [start + timedelta(days=offset) for offset in range(days)]


async def _allowed_section_ids(session: Any, ctx: Any) -> set[str] | None:
    """Department-scoped roles only see their own sections."""
    if getattr(ctx, "scope_class", None) != "department":
        return None
    department_id = getattr(ctx, "department_id", None)
    if not department_id:
        return set()
    from app.models.department import Program, Section

    rows = await session.execute(
        scope_select(select(Section.id), Section)
        .join(Program, Section.program_id == Program.id)
        .where(Program.department_id == department_id)
    )
    return {row[0] for row in rows.all()}


async def _leave(session: Any, leave_request_id: str) -> LeaveRequest:
    leave = await session.scalar(
        scope_select(select(LeaveRequest), LeaveRequest).where(
            LeaveRequest.id == leave_request_id
        )
    )
    if leave is None:
        raise SubstitutionError("LEAVE_NOT_FOUND", "Leave request not found", 404)
    return leave


async def _affected(
    session: Any,
    leave: LeaveRequest,
    allowed_sections: set[str] | None,
) -> list[dict[str, Any]]:
    """Resolve the faculty's real periods for each day of the leave."""
    version_rows = await session.execute(
        scope_select(select(TimetableVersion.section_id), TimetableVersion)
        .join(TimetableEntry, TimetableEntry.version_id == TimetableVersion.id)
        .where(
            TimetableVersion.status == "published",
            TimetableEntry.faculty_id == leave.faculty_id,
        )
        .distinct()
    )
    section_ids = {row[0] for row in version_rows.all() if row[0]}
    if allowed_sections is not None:
        section_ids &= allowed_sections

    affected: list[dict[str, Any]] = []
    for day in _dates(leave.from_date, leave.to_date):
        for section_id in sorted(section_ids):
            resolved = await TimetableResolver(session).resolve(
                leave.institution_id or "", section_id, day
            )
            for entry in resolved.get("entries", []):
                if entry.get("faculty_id") != leave.faculty_id:
                    continue
                if entry.get("entry_kind") != "class":
                    continue
                if entry.get("slot_type") == "break":
                    continue
                affected.append(
                    {
                        "date": day.isoformat(),
                        "entry_id": entry["entry_id"],
                        "section_id": section_id,
                        "period_number": entry.get("period_number"),
                        "period_start": entry.get("period_start"),
                        "period_end": entry.get("period_end"),
                        "course_code": entry.get("course_code"),
                        "room_id": entry.get("room_id"),
                        "is_lab": entry.get("is_lab", False),
                    }
                )
    return affected


async def _conflicts(
    session: Any,
    substitute_faculty_id: str,
    affected: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    conflicts: list[dict[str, Any]] = []
    by_date: dict[str, set[str]] = {}
    for item in affected:
        by_date.setdefault(item["date"], set()).add(item["section_id"])

    for day_str, sections in by_date.items():
        day = date.fromisoformat(day_str)
        for section_id in sections:
            resolved = await TimetableResolver(session).resolve(
                await _tenant_for_section(session, section_id), section_id, day
            )
            for entry in resolved.get("entries", []):
                if entry.get("faculty_id") != substitute_faculty_id:
                    continue
                conflicts.append(
                    {
                        "type": "double_booked",
                        "date": day_str,
                        "section_id": section_id,
                        "period_number": entry.get("period_number"),
                        "course_code": entry.get("course_code"),
                    }
                )

        leave_clash = await session.scalar(
            scope_select(select(LeaveRequest), LeaveRequest).where(
                LeaveRequest.faculty_id == substitute_faculty_id,
                LeaveRequest.status == "approved",
                LeaveRequest.from_date <= day,
                LeaveRequest.to_date >= day,
            )
        )
        if leave_clash is not None:
            conflicts.append(
                {
                    "type": "substitute_on_leave",
                    "date": day_str,
                    "leave_request_id": leave_clash.id,
                }
            )
    return conflicts


async def _tenant_for_section(session: Any, section_id: str) -> str:
    from app.models.department import Section

    tenant = await session.scalar(
        scope_select(select(Section.institution_id), Section).where(
            Section.id == section_id
        )
    )
    return tenant or ""


async def preview(leave_request_id: str, ctx: Any) -> dict[str, Any]:
    factory = get_session_factory()
    async with factory() as session:
        leave = await _leave(session, leave_request_id)
        allowed = await _allowed_section_ids(session, ctx)
        affected = await _affected(session, leave, allowed)
        conflicts: list[dict[str, Any]] = []
        if leave.substitute_faculty_id:
            conflicts = await _conflicts(
                session, leave.substitute_faculty_id, affected
            )
        return {
            "leave_request_id": leave.id,
            "faculty_id": leave.faculty_id,
            "substitute_faculty_id": leave.substitute_faculty_id,
            "status": leave.status,
            "from_date": leave.from_date.isoformat(),
            "to_date": leave.to_date.isoformat(),
            "affected": affected,
            "conflicts": conflicts,
            "can_assign": leave.status == "approved",
        }


async def assign(
    leave_request_id: str,
    substitute_faculty_id: str,
    ctx: Any,
    *,
    entry_ids: list[int] | None = None,
    dates: list[str] | None = None,
    room_id: str | None = None,
) -> dict[str, Any]:
    factory = get_session_factory()
    async with factory() as session:
        leave = await _leave(session, leave_request_id)
        if leave.status != "approved":
            raise SubstitutionError(
                "LEAVE_NOT_APPROVED", "Only approved leave can be substituted"
            )
        if substitute_faculty_id == leave.faculty_id:
            raise SubstitutionError(
                "INVALID_SUBSTITUTE", "Substitute must differ from the faculty on leave"
            )

        allowed = await _allowed_section_ids(session, ctx)
        affected = await _affected(session, leave, allowed)
        if entry_ids:
            affected = [a for a in affected if a["entry_id"] in set(entry_ids)]
        if dates:
            wanted = set(dates)
            affected = [a for a in affected if a["date"] in wanted]
        if not affected:
            raise SubstitutionError("NOTHING_TO_ASSIGN", "No affected periods")

        conflicts = await _conflicts(session, substitute_faculty_id, affected)
        if conflicts:
            raise SubstitutionError(
                "SUBSTITUTE_CONFLICT",
                f"Substitute has conflicts: {conflicts[:3]}",
                409,
            )

        created = 0
        for item in affected:
            existing = await session.scalar(
                select(TimetableEntryOverride).where(
                    TimetableEntryOverride.entry_id == item["entry_id"],
                    TimetableEntryOverride.date
                    == date.fromisoformat(item["date"]),
                    TimetableEntryOverride.status == "active",
                )
            )
            if existing is not None:
                continue
            session.add(
                TimetableEntryOverride(
                    entry_id=item["entry_id"],
                    date=date.fromisoformat(item["date"]),
                    faculty_id=substitute_faculty_id,
                    room_id=room_id,
                    reason=f"Substitution for leave {leave_request_id}",
                    original_faculty_id=leave.faculty_id,
                    leave_request_id=leave_request_id,
                    status="active",
                    created_by=getattr(ctx, "user_id", None),
                )
            )
            created += 1

        await record_tenant_audit(
            session,
            institution_id=leave.institution_id or getattr(ctx, "institution_id", ""),
            actor_id=getattr(ctx, "user_id", ""),
            action="SUBSTITUTION_ASSIGNED",
            target_id=leave_request_id,
            detail={
                "substitute_faculty_id": substitute_faculty_id,
                "original_faculty_id": leave.faculty_id,
                "overrides_created": created,
            },
        )
        await session.commit()

    await _broadcast(
        leave,
        substitute_faculty_id,
        affected,
        event="FACULTY_REASSIGNED",
        action="reassigned",
    )
    return {"created": created, "affected": len(affected)}


async def cancel(leave_request_id: str, ctx: Any) -> dict[str, Any]:
    factory = get_session_factory()
    async with factory() as session:
        leave = await _leave(session, leave_request_id)
        rows = (
            await session.execute(
                select(TimetableEntryOverride).where(
                    TimetableEntryOverride.leave_request_id == leave_request_id,
                    TimetableEntryOverride.status == "active",
                )
            )
        ).scalars().all()
        for row in rows:
            row.status = "cancelled"
        await record_tenant_audit(
            session,
            institution_id=leave.institution_id or getattr(ctx, "institution_id", ""),
            actor_id=getattr(ctx, "user_id", ""),
            action="SUBSTITUTION_CANCELLED",
            target_id=leave_request_id,
            detail={"overrides_cancelled": len(rows)},
        )
        await session.commit()

    if rows:
        await _broadcast(
            leave,
            leave.faculty_id,
            [
                {
                    "entry_id": row.entry_id,
                    "date": row.date.isoformat(),
                    "section_id": "",
                }
                for row in rows
            ],
            event="SCHEDULE_UPDATED",
            action="updated",
        )
    return {"cancelled": len(rows)}


async def _broadcast(
    leave: LeaveRequest,
    effective_faculty_id: str,
    affected: list[dict[str, Any]],
    *,
    event: str,
    action: str,
) -> None:
    """Notify boards, both faculty and students; never block the write."""
    try:
        from app.models.board_profile import BoardProfile
        from app.services.board.board_hydration_service import BoardHydrationService
        from app.services.system.websocket_manager import manager

        rooms = {item.get("room_id") for item in affected if item.get("room_id")}
        sections = {item.get("section_id") for item in affected if item.get("section_id")}

        factory = get_session_factory()
        board_ids: list[str] = []
        if rooms:
            async with factory() as session:
                rows = await session.execute(
                    scope_select(select(BoardProfile.user_id), BoardProfile).where(
                        BoardProfile.room_id.in_(rooms),
                        BoardProfile.status == "active",
                    )
                )
                board_ids = [row[0] for row in rows.all()]

        payload = {
            "type": event,
            "event": event,
            "action": action,
            "leave_request_id": leave.id,
            "faculty_id": leave.faculty_id,
            "new_faculty_id": effective_faculty_id,
        }
        for board_id in board_ids:
            await manager.broadcast_to_board(board_id, payload)
        await manager.broadcast_to_faculty(leave.faculty_id, payload)
        if effective_faculty_id != leave.faculty_id:
            await manager.broadcast_to_faculty(effective_faculty_id, payload)
        for section_id in sections:
            await manager.broadcast_to_section(section_id, payload)

        for room_id in rooms:
            await BoardHydrationService.invalidate(room_id)
    except Exception as exc:  # pragma: no cover - delivery must not fail the write
        logger.warning("Substitution notification failed: %s", exc)
