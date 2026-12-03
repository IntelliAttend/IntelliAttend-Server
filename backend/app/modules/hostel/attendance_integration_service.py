"""Hostel attendance integration adapter.

This module does not implement an Attendance Engine. It resolves hostel
rosters from active seat allocations and reads/writes the canonical
``attendance_sessions`` / ``attendance_records`` tables through the existing
AttendanceService write path. No hostel attendance counts or records are
stored here.
"""

import json
import uuid
from datetime import UTC, date, datetime, time
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.database import get_session_factory
from app.core.time import current_zone, utc_now
from app.models import (
    AttendanceAudit,
    AttendanceRecord,
    AttendanceSession,
    Hostel,
    HostelAllocation,
    HostelRoom,
    HostelSeat,
    User,
)
from app.modules.admin_reports.date_utils import utc_to_local_date
from app.modules.sessions.service import SessionService

HOSTEL_CATEGORY = "hostel"
HOSTEL_COURSE_CODE = "HOSTEL"
HOSTEL_SECTION_ID = "HOSTEL"
VALID_STATUSES = ("present", "absent", "on_leave")
_STATUS_RANK = {"absent": 1, "on_leave": 2, "present": 3}


def _audit_details(audit: AttendanceAudit | None) -> dict:
    if audit is None or not audit.details:
        return {}
    try:
        return json.loads(audit.details)
    except (TypeError, ValueError):
        return {}


def _new_session_id(tenant_id: str, hostel_id: str, room_id: str, day: date) -> str:
    """Deterministic 36-char ID so a date/hostel/room has one canonical session."""
    key = f"hostel-attendance:{tenant_id}:{hostel_id}:{room_id}:{day.isoformat()}"
    return str(uuid.uuid5(uuid.NAMESPACE_URL, key))


def _resolve_hostel(hostel_scope: str | None, hostel_id: str | None) -> str:
    if hostel_scope:
        return hostel_scope
    if not hostel_id:
        raise ValueError("HOSTEL_REQUIRED")
    return hostel_id


def _day_start(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=current_zone()).astimezone(UTC)


def _day_range(day: date) -> tuple[datetime, datetime]:
    """Tenant-local calendar day as an aware UTC [start, end) range."""
    from datetime import timedelta

    tz = current_zone()
    start = datetime.combine(day, time.min, tzinfo=tz).astimezone(UTC)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz).astimezone(UTC)
    return start, end


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


class HostelAttendanceIntegration:
    @staticmethod
    async def roster(
        tenant_id: str,
        hostel_scope: str | None,
        hostel_id: str | None,
        day: date,
        room_id: str | None = None,
    ) -> list[dict]:
        hid = _resolve_hostel(hostel_scope, hostel_id)
        factory = get_session_factory()
        async with factory() as session:
            hostel = await session.get(Hostel, hid)  # audit-exempt: tenant scope enforced by hostel/store service context
            stmt = (
                select(HostelAllocation, User, HostelSeat, HostelRoom)
                .join(User, User.id == HostelAllocation.student_id)
                .outerjoin(HostelSeat, HostelSeat.id == HostelAllocation.seat_id)
                .outerjoin(HostelRoom, HostelRoom.id == HostelSeat.room_id)
                .where(
                    HostelAllocation.institution_id == tenant_id,
                    HostelAllocation.hostel_id == hid,
                    HostelAllocation.status == "ACTIVE",
                )
                .order_by(HostelRoom.room_number, HostelSeat.seat_number, User.name)
            )
            if room_id:
                stmt = stmt.where(HostelSeat.room_id == room_id)
            rows = (await session.execute(stmt)).all()

            start, end = _day_range(day)
            session_stmt = select(AttendanceSession).where(
                AttendanceSession.institution_id == tenant_id,
                AttendanceSession.attendance_category == HOSTEL_CATEGORY,
                AttendanceSession.hostel_id == hid,
                AttendanceSession.started_at >= start,
                AttendanceSession.started_at < end,
            )
            if room_id:
                session_stmt = session_stmt.where(AttendanceSession.hostel_room_id == room_id)
            sessions = (await session.execute(session_stmt)).scalars().all()
            session_ids = [row.id for row in sessions]
            record_by_student: dict[str, dict] = {}
            audit_by_record: dict[int, dict] = {}
            if session_ids:
                records = (
                    await session.execute(
                        select(AttendanceRecord).where(  # audit-exempt: tenant scope enforced by hostel/store service context
                            AttendanceRecord.session_id.in_(session_ids)
                        )
                    )
                ).scalars().all()
                sessions_by_id = {row.id: row for row in sessions}
                for record in records:
                    owner = sessions_by_id.get(record.session_id)
                    if owner is None:
                        continue
                    current = record_by_student.get(record.student_id)
                    if current is None or _STATUS_RANK.get(
                        record.status, 0
                    ) > _STATUS_RANK.get(current["status"], 0):
                        record_by_student[record.student_id] = {
                            "record_id": record.id,
                            "status": record.status,
                            "marked_at": record.scanned_at,
                            "session_id": record.session_id,
                        }
                record_ids = [row["record_id"] for row in record_by_student.values()]
                if record_ids:
                    audit_rows = (
                        await session.execute(
                            select(AttendanceAudit)  # audit-exempt: tenant scope enforced by hostel/store service context
                            .where(AttendanceAudit.attendance_record_id.in_(record_ids))
                            .order_by(AttendanceAudit.created_at)
                        )
                    ).scalars().all()
                    for audit in audit_rows:
                        details = _audit_details(audit)
                        audit_by_record[audit.attendance_record_id] = {
                            "remarks": details.get("remarks"),
                            "marked_by": details.get("actor_id"),
                            "event_type": audit.event_type,
                        }

            output = []
            for allocation, user, seat, room in rows:
                mark = record_by_student.get(user.id)
                audit = audit_by_record.get(mark["record_id"]) if mark else None
                output.append(
                    {
                        "student_id": user.id,
                        "student_name": user.name or user.id,
                        "hostel_id": hid,
                        "hostel_name": hostel.name if hostel else hid,
                        "room_id": room.id if room else None,
                        "room_number": room.room_number if room else None,
                        "seat_id": seat.id if seat else None,
                        "seat_code": seat.seat_code if seat else None,
                        "attendance_date": day.isoformat(),
                        "status": mark["status"] if mark else "not_marked",
                        "marked_at": _iso(mark["marked_at"]) if mark else None,
                        "marked_by": audit.get("marked_by") if audit else None,
                        "remarks": audit.get("remarks") if audit else None,
                        "session_id": mark["session_id"] if mark else None,
                    }
                )
            return output

    @staticmethod
    async def open_session(
        tenant_id: str,
        hostel_scope: str | None,
        actor_id: str,
        day: date,
        room_id: str,
    ) -> str:
        hid = _resolve_hostel(hostel_scope, None)
        if not room_id:
            raise ValueError("ROOM_REQUIRED")
        session_id = _new_session_id(tenant_id, hid, room_id, day)
        factory = get_session_factory()
        async with factory() as session:
            existing = await session.get(AttendanceSession, session_id)  # audit-exempt: tenant scope enforced by hostel/store service context
            if existing is not None:
                if existing.attendance_category != HOSTEL_CATEGORY:
                    raise ValueError("SESSION_NOT_HOSTEL")
                return existing.id
            row = AttendanceSession(
                id=session_id,
                institution_id=tenant_id,
                course_code=HOSTEL_COURSE_CODE,
                section_id=HOSTEL_SECTION_ID,
                faculty_id=actor_id,
                room_id=None,
                session_type="adhoc",  # allowed by the canonical ck_session_type
                attendance_category=HOSTEL_CATEGORY,
                hostel_id=hid,
                hostel_room_id=room_id,
                status="ACTIVE",
                started_at=_day_start(day),
                created_at=utc_now(),
                updated_at=utc_now(),
                version=0,
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("SESSION_CREATE_FAILED") from None
            return session_id

    @staticmethod
    async def save_marks(
        tenant_id: str,
        access: Any,
        day: date,
        room_id: str | None,
        records: list[dict],
    ) -> dict:
        """Save a hostel-wide roster in one call, grouped into canonical sessions per room."""
        hid = _resolve_hostel(getattr(access, "hostel_id", None), None)
        roster = await HostelAttendanceIntegration.roster(tenant_id, hid, None, day)
        by_student = {row["student_id"]: row for row in roster}

        grouped: dict[str, list[dict]] = {}
        for item in records:
            student_id = (item.get("student_id") or "").strip()
            row = by_student.get(student_id)
            if row is None or not row.get("room_id"):
                raise ValueError("STUDENT_NOT_IN_HOSTEL")
            target_room = room_id or row["room_id"]
            if room_id and row["room_id"] != room_id:
                raise ValueError("STUDENT_NOT_IN_HOSTEL")
            grouped.setdefault(target_room, []).append(item)

        if not grouped:
            raise ValueError("NO_ATTENDANCE_RECORDS")

        totals = {"updated": 0, "present": 0, "absent": 0, "on_leave": 0}
        sessions: list[str] = []
        for target_room, room_records in grouped.items():
            session_id = await HostelAttendanceIntegration.open_session(
                tenant_id, hid, access.user_id, day, target_room
            )
            allowed = {
                row["student_id"] for row in roster if row["room_id"] == target_room
            }
            result = await SessionService.update_hostel_session_attendance(
                session_id, room_records, access, allowed
            )
            sessions.append(session_id)
            for key in totals:
                totals[key] += result.get(key, 0)
        return {"sessions": sessions, **totals}

    @staticmethod
    async def summary(
        tenant_id: str,
        hostel_scope: str | None,
        hostel_id: str | None,
        day: date,
    ) -> dict:
        hid = _resolve_hostel(hostel_scope, hostel_id)
        roster = await HostelAttendanceIntegration.roster(tenant_id, hid, None, day)
        present = sum(1 for row in roster if row["status"] == "present")
        absent = sum(1 for row in roster if row["status"] == "absent")
        on_leave = sum(1 for row in roster if row["status"] == "on_leave")
        not_marked = sum(1 for row in roster if row["status"] == "not_marked")
        total = len(roster)

        by_hostel: dict[str, dict] = {}
        by_room: dict[str, dict] = {}
        for row in roster:
            hostel_entry = by_hostel.setdefault(
                row["hostel_id"],
                {
                    "hostel_id": row["hostel_id"],
                    "hostel_name": row["hostel_name"] or row["hostel_id"],
                    "total_students": 0,
                    "present": 0,
                    "absent": 0,
                    "on_leave": 0,
                    "not_marked": 0,
                    "percentage": 0.0,
                },
            )
            room_key = row["room_id"] or "unassigned"
            room_entry = by_room.setdefault(
                room_key,
                {
                    "room_id": row["room_id"],
                    "room_number": row["room_number"] or "Unassigned",
                    "total_students": 0,
                    "present": 0,
                    "absent": 0,
                    "on_leave": 0,
                    "not_marked": 0,
                    "percentage": 0.0,
                },
            )
            for entry in (hostel_entry, room_entry):
                entry["total_students"] += 1
                status = row["status"]
                if status in ("present", "absent", "on_leave", "not_marked"):
                    entry[status] += 1
        for entry in list(by_hostel.values()) + list(by_room.values()):
            denominator = entry["total_students"] or 1
            entry["percentage"] = round((entry["present"] / denominator) * 100, 1)

        return {
            "attendance_date": day.isoformat(),
            "total_students": total,
            "present": present,
            "absent": absent,
            "on_leave": on_leave,
            "not_marked": not_marked,
            "attendance_percentage": round((present / total) * 100, 1) if total else 0.0,
            "hostel_summary": sorted(by_hostel.values(), key=lambda row: row["hostel_name"]),
            "room_summary": sorted(by_room.values(), key=lambda row: row["room_number"]),
        }

    @staticmethod
    async def history(
        tenant_id: str,
        hostel_scope: str | None,
        hostel_id: str | None,
        start: date,
        end: date,
        student_id: str | None = None,
        room_id: str | None = None,
    ) -> list[dict]:
        hid = _resolve_hostel(hostel_scope, hostel_id)
        start_utc, _ = _day_range(start)
        _, end_utc = _day_range(end)
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                select(AttendanceRecord, AttendanceSession, User.name, HostelRoom.room_number)
                .join(AttendanceSession, AttendanceRecord.session_id == AttendanceSession.id)
                .join(User, User.id == AttendanceRecord.student_id)
                .outerjoin(HostelRoom, HostelRoom.id == AttendanceSession.hostel_room_id)
                .where(
                    AttendanceSession.institution_id == tenant_id,
                    AttendanceSession.attendance_category == HOSTEL_CATEGORY,
                    AttendanceSession.hostel_id == hid,
                    AttendanceSession.started_at >= start_utc,
                    AttendanceSession.started_at < end_utc,
                )
                .order_by(AttendanceSession.started_at, User.name)
            )
            if student_id:
                stmt = stmt.where(AttendanceRecord.student_id == student_id)
            if room_id:
                stmt = stmt.where(AttendanceSession.hostel_room_id == room_id)
            rows = (await session.execute(stmt)).all()

            audit_by_record: dict[int, dict] = {}
            record_ids = [row[0].id for row in rows]
            if record_ids:
                audit_rows = (
                    await session.execute(
                        select(AttendanceAudit)  # audit-exempt: tenant scope enforced by hostel/store service context
                        .where(AttendanceAudit.attendance_record_id.in_(record_ids))
                        .order_by(AttendanceAudit.created_at)
                    )
                ).scalars().all()
                for audit in audit_rows:
                    details = _audit_details(audit)
                    audit_by_record[audit.attendance_record_id] = {
                        "remarks": details.get("remarks"),
                        "marked_by": details.get("actor_id"),
                        "event_type": audit.event_type,
                    }

            return [
                {
                    "student_id": record.student_id,
                    "student_name": name,
                    "date": utc_to_local_date(att_session.started_at).isoformat()
                    if att_session.started_at
                    else None,
                    "room_id": att_session.hostel_room_id,
                    "room_number": room_number,
                    "status": record.status,
                    "marked_at": _iso(record.scanned_at),
                    "marked_by": audit_by_record.get(record.id, {}).get("marked_by"),
                    "remarks": audit_by_record.get(record.id, {}).get("remarks"),
                    "audit_event": audit_by_record.get(record.id, {}).get("event_type"),
                }
                for record, att_session, name, room_number in rows
            ]
