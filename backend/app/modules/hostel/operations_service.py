"""Daily hostel attendance, approved-leave verification and guest beds.

Absence never frees a bed. A temporary guest allocation is only legal for a
vacant seat or for an occupied seat backed by an approved leave record covering
the requested window. Permanent allocations are never modified here.
"""

import uuid
from datetime import UTC, date, datetime, time
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from app.core.database import get_session_factory
from app.models import (
    Hostel,
    HostelAllocation,
    HostelAttendance,
    HostelBedAllocationHistory,
    HostelBedTemporaryAvailability,
    HostelGuestAllocation,
    HostelGuestRecord,
    HostelLeaveRecord,
    HostelRoom,
    HostelSeat,
    User,
)
from app.modules.hostel.service import _get_scoped, _scoped_query

_ACTIVE_GUEST_STATUSES = ("APPROVED", "CHECKED_IN")


def _new_id() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(UTC)


def _resolve_hostel(hostel_scope: str | None, hostel_id: str | None) -> str:
    if hostel_scope:
        return hostel_scope
    if not hostel_id:
        raise ValueError("HOSTEL_REQUIRED")
    return hostel_id


def _aware(value: datetime) -> datetime:
    """SQLite returns naive datetimes even for timezone-aware columns."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _start_of_day(value: date) -> datetime:
    return datetime.combine(value, time.min, tzinfo=UTC)


def _end_of_day(value: date) -> datetime:
    return datetime.combine(value, time.max, tzinfo=UTC)


def _iso(value: Any) -> str | None:
    return value.isoformat() if value else None


async def _history(
    session: Any,
    tenant_id: str,
    hostel_id: str,
    seat_id: str | None,
    allocation_type: str,
    reference_id: str,
    action: str,
    actor_id: str | None,
    *,
    from_status: str | None = None,
    to_status: str | None = None,
    valid_from: datetime | None = None,
    valid_until: datetime | None = None,
    student_id: str | None = None,
    guest_id: str | None = None,
    remarks: str | None = None,
) -> None:
    session.add(
        HostelBedAllocationHistory(
            id=_new_id(),
            institution_id=tenant_id,
            hostel_id=hostel_id,
            seat_id=seat_id,
            allocation_type=allocation_type,
            reference_id=reference_id,
            student_id=student_id,
            guest_id=guest_id,
            action=action,
            from_status=from_status,
            to_status=to_status,
            valid_from=valid_from,
            valid_until=valid_until,
            actor_id=actor_id,
            remarks=remarks,
            created_at=_now(),
        )
    )


async def _seat_context(session: Any, seat: HostelSeat) -> tuple[str | None, str | None]:
    room = (
        await session.execute(select(HostelRoom).where(HostelRoom.id == seat.room_id))
    ).scalar_one_or_none()
    return (room.room_number if room else None, seat.seat_code)


async def _active_allocation_for_seat(
    session: Any, tenant_id: str, seat_id: str
) -> HostelAllocation | None:
    return (
        await session.execute(
            select(HostelAllocation).where(
                HostelAllocation.institution_id == tenant_id,
                HostelAllocation.seat_id == seat_id,
                HostelAllocation.status == "ACTIVE",
            )
        )
    ).scalar_one_or_none()


async def _overlapping_guest_allocation(
    session: Any, tenant_id: str, seat_id: str, valid_from: datetime, valid_until: datetime
) -> HostelGuestAllocation | None:
    return (
        await session.execute(
            select(HostelGuestAllocation).where(
                HostelGuestAllocation.institution_id == tenant_id,
                HostelGuestAllocation.seat_id == seat_id,
                HostelGuestAllocation.status.in_(_ACTIVE_GUEST_STATUSES),
                HostelGuestAllocation.valid_from < valid_until,
                HostelGuestAllocation.valid_until > valid_from,
            )
        )
    ).scalar_one_or_none()


def _approved_leave_covers(leave: HostelLeaveRecord | None, start: datetime, end: datetime) -> bool:
    return bool(
        leave
        and leave.status == "APPROVED"
        and _aware(leave.valid_from) <= start
        and _aware(leave.valid_until) >= end
    )


class HostelOperationsService:
    # ── Attendance ─────────────────────────────────────────────────────────

    @staticmethod
    async def _registered_students(
        session: Any, tenant_id: str, hostel_id: str
    ) -> list[tuple[str, str, str | None, str | None]]:
        rows = (
            await session.execute(
                select(HostelAllocation, User, HostelSeat)
                .join(User, User.id == HostelAllocation.student_id)
                .outerjoin(HostelSeat, HostelSeat.id == HostelAllocation.seat_id)
                .where(
                    HostelAllocation.institution_id == tenant_id,
                    HostelAllocation.hostel_id == hostel_id,
                    HostelAllocation.status == "ACTIVE",
                )
                .order_by(User.name)
            )
        ).all()
        result = []
        for allocation, user, seat in rows:
            room_number, seat_code = await _seat_context(session, seat) if seat else (None, None)
            result.append((user.id, user.name, room_number, seat_code))
        return result

    @staticmethod
    async def list_attendance(
        tenant_id: str,
        hostel_scope: str | None,
        hostel_id: str | None,
        day: date,
        student_id: str | None = None,
    ) -> list[dict]:
        hid = _resolve_hostel(hostel_scope, hostel_id)
        factory = get_session_factory()
        async with factory() as session:
            students = await HostelOperationsService._registered_students(session, tenant_id, hid)
            if student_id:
                students = [row for row in students if row[0] == student_id]
            rows = (
                await session.execute(
                    select(HostelAttendance).where(
                        HostelAttendance.institution_id == tenant_id,
                        HostelAttendance.hostel_id == hid,
                        HostelAttendance.attendance_date == day,
                    )
                )
            ).scalars().all()
            by_student = {row.student_id: row for row in rows}
            hostel = (
                await session.execute(select(Hostel).where(Hostel.id == hid))
            ).scalar_one_or_none()
            output = []
            for sid, name, room_number, seat_code in students:
                row = by_student.get(sid)
                output.append(
                    {
                        "id": row.id if row else "",
                        "hostel_id": hid,
                        "student_id": sid,
                        "student_name": name,
                        "hostel_name": hostel.name if hostel else hid,
                        "room_number": row.room_number if row else room_number,
                        "seat_code": row.seat_code if row else seat_code,
                        "attendance_date": day,
                        "status": row.status if row else "NOT_MARKED",
                        "check_in_at": row.check_in_at if row else None,
                        "check_out_at": row.check_out_at if row else None,
                        "expected_return_at": row.expected_return_at if row else None,
                        "remarks": row.remarks if row else None,
                    }
                )
            return output

    @staticmethod
    async def upsert_attendance(
        tenant_id: str, hostel_scope: str | None, actor_id: str, day: date, records: list[dict]
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            students = {
                row[0]: row for row in await HostelOperationsService._registered_students(session, tenant_id, hostel_scope or "")
            } if hostel_scope else {}
            if not hostel_scope:
                allocations = (
                    await session.execute(
                        select(HostelAllocation).where(
                            HostelAllocation.institution_id == tenant_id,
                            HostelAllocation.status == "ACTIVE",
                        )
                    )
                ).scalars().all()
                students = {
                    row.student_id: (row.student_id, None, None, None) for row in allocations
                }
            saved = 0
            for item in records:
                context = students.get(item["student_id"])
                if context is None:
                    raise ValueError("STUDENT_NOT_IN_HOSTEL")
                hostel_id = hostel_scope or (
                    await session.execute(
                        select(HostelAllocation.hostel_id).where(
                            HostelAllocation.institution_id == tenant_id,
                            HostelAllocation.student_id == item["student_id"],
                            HostelAllocation.status == "ACTIVE",
                        )
                    )
                ).scalar_one()
                row = (
                    await session.execute(
                        select(HostelAttendance).where(
                            HostelAttendance.institution_id == tenant_id,
                            HostelAttendance.hostel_id == hostel_id,
                            HostelAttendance.student_id == item["student_id"],
                            HostelAttendance.attendance_date == day,
                        )
                    )
                ).scalar_one_or_none()
                if row is None:
                    row = HostelAttendance(
                        id=_new_id(),
                        institution_id=tenant_id,
                        hostel_id=hostel_id,
                        student_id=item["student_id"],
                        attendance_date=day,
                    )
                    session.add(row)
                row.room_number = context[2]
                row.seat_code = context[3]
                row.status = item["status"]
                row.check_in_at = item.get("check_in_at")
                row.check_out_at = item.get("check_out_at")
                row.expected_return_at = item.get("expected_return_at")
                row.remarks = item.get("remarks")
                row.marked_by = actor_id
                saved += 1
            await session.commit()
            return {"saved": saved, "attendance_date": day.isoformat()}

    @staticmethod
    async def attendance_dashboard(
        tenant_id: str, hostel_scope: str | None, hostel_id: str | None, day: date
    ) -> dict:
        hid = _resolve_hostel(hostel_scope, hostel_id)
        roster = await HostelOperationsService.list_attendance(tenant_id, hostel_scope, hid, day)
        counts = {
            "PRESENT": 0,
            "ABSENT": 0,
            "ON_LEAVE": 0,
            "OUTSIDE_HOSTEL": 0,
            "NOT_MARKED": 0,
        }
        expected = 0
        for row in roster:
            counts[row["status"]] = counts.get(row["status"], 0) + 1
            if row["status"] == "OUTSIDE_HOSTEL" and row["expected_return_at"]:
                expected += 1
        return {
            "attendance_date": day,
            "total_students": len(roster),
            "present": counts["PRESENT"],
            "absent": counts["ABSENT"],
            "on_leave": counts["ON_LEAVE"],
            "outside_hostel": counts["OUTSIDE_HOSTEL"],
            "expected_to_return": expected,
            "not_marked": counts["NOT_MARKED"],
        }

    # ── Leave records ──────────────────────────────────────────────────────

    @staticmethod
    async def list_leaves(
        tenant_id: str, hostel_scope: str | None, hostel_id: str | None, status: str | None = None
    ) -> list[dict]:
        hid = _resolve_hostel(hostel_scope, hostel_id)
        factory = get_session_factory()
        async with factory() as session:
            stmt = _scoped_query(
                select(HostelLeaveRecord, User)
                .join(User, User.id == HostelLeaveRecord.student_id),
                HostelLeaveRecord,
                tenant_id,
                hostel_scope,
                hid,
            )
            if status:
                stmt = stmt.where(HostelLeaveRecord.status == status)
            rows = (await session.execute(stmt.order_by(HostelLeaveRecord.valid_from.desc()))).all()
            return [
                {
                    "id": leave.id,
                    "hostel_id": leave.hostel_id,
                    "student_id": leave.student_id,
                    "student_name": user.name,
                    "leave_type": leave.leave_type,
                    "reason": leave.reason,
                    "valid_from": leave.valid_from,
                    "valid_until": leave.valid_until,
                    "status": leave.status,
                    "approved_by": leave.approved_by,
                    "approved_at": leave.approved_at,
                }
                for leave, user in rows
            ]

    @staticmethod
    async def create_leave(
        tenant_id: str, hostel_scope: str | None, actor_id: str, data: dict
    ) -> dict:
        hid = _resolve_hostel(hostel_scope, data.get("hostel_id"))
        if hostel_scope and hostel_scope != hid:
            raise ValueError("HOSTEL_SCOPE_DENIED")
        if data["valid_until"] <= data["valid_from"]:
            raise ValueError("INVALID_LEAVE_RANGE")
        factory = get_session_factory()
        async with factory() as session:
            allocation = (
                await session.execute(
                    select(HostelAllocation).where(
                        HostelAllocation.institution_id == tenant_id,
                        HostelAllocation.hostel_id == hid,
                        HostelAllocation.student_id == data["student_id"],
                        HostelAllocation.status == "ACTIVE",
                    )
                )
            ).scalar_one_or_none()
            if allocation is None:
                raise ValueError("STUDENT_NOT_IN_HOSTEL")
            row = HostelLeaveRecord(
                id=_new_id(),
                institution_id=tenant_id,
                hostel_id=hid,
                student_id=data["student_id"],
                leave_type=data.get("leave_type") or "OTHER",
                reason=data.get("reason"),
                valid_from=data["valid_from"],
                valid_until=data["valid_until"],
                created_by=actor_id,
            )
            session.add(row)
            await session.commit()
            return {
                "id": row.id,
                "hostel_id": row.hostel_id,
                "student_id": row.student_id,
                "leave_type": row.leave_type,
                "reason": row.reason,
                "valid_from": row.valid_from,
                "valid_until": row.valid_until,
                "status": row.status,
                "approved_by": None,
                "approved_at": None,
            }

    @staticmethod
    async def decide_leave(
        tenant_id: str, hostel_scope: str | None, leave_id: str, actor_id: str, data: dict
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_scoped(
                session, HostelLeaveRecord, tenant_id, hostel_scope, leave_id, "LEAVE_NOT_FOUND"
            )
            row.status = data["decision"]
            row.approved_by = actor_id if data["decision"] == "APPROVED" else None
            row.approved_at = _now() if data["decision"] == "APPROVED" else None
            await session.commit()
            return {
                "id": row.id,
                "hostel_id": row.hostel_id,
                "student_id": row.student_id,
                "leave_type": row.leave_type,
                "reason": row.reason,
                "valid_from": row.valid_from,
                "valid_until": row.valid_until,
                "status": row.status,
                "approved_by": row.approved_by,
                "approved_at": row.approved_at,
            }

    # ── Temporary beds ─────────────────────────────────────────────────────

    @staticmethod
    async def eligible_beds(
        tenant_id: str,
        hostel_scope: str | None,
        hostel_id: str | None,
        valid_from: datetime,
        valid_until: datetime,
    ) -> list[dict]:
        hid = _resolve_hostel(hostel_scope, hostel_id)
        factory = get_session_factory()
        async with factory() as session:
            seats = (
                await session.execute(
                    select(HostelSeat, HostelRoom)
                    .join(HostelRoom, HostelRoom.id == HostelSeat.room_id)
                    .where(
                        HostelSeat.institution_id == tenant_id,
                        HostelSeat.hostel_id == hid,
                    )
                    .order_by(HostelRoom.room_number, HostelSeat.seat_number)
                )
            ).all()
            output = []
            for seat, room in seats:
                if seat.status != "AVAILABLE":
                    continue
                if await _overlapping_guest_allocation(session, tenant_id, seat.id, valid_from, valid_until):
                    continue
                allocation = await _active_allocation_for_seat(session, tenant_id, seat.id)
                if allocation is None:
                    output.append(
                        {
                            "seat_id": seat.id,
                            "seat_code": seat.seat_code,
                            "room_number": room.room_number,
                            "student_id": None,
                            "leave_record_id": None,
                            "source": "VACANT",
                        }
                    )
                    continue
                leave = (
                    await session.execute(
                        select(HostelLeaveRecord).where(
                            HostelLeaveRecord.institution_id == tenant_id,
                            HostelLeaveRecord.student_id == allocation.student_id,
                            HostelLeaveRecord.status == "APPROVED",
                            HostelLeaveRecord.valid_from <= valid_until,
                            HostelLeaveRecord.valid_until >= valid_from,
                        )
                    )
                ).scalar_one_or_none()
                if leave:
                    output.append(
                        {
                            "seat_id": seat.id,
                            "seat_code": seat.seat_code,
                            "room_number": room.room_number,
                            "student_id": allocation.student_id,
                            "leave_record_id": leave.id,
                            "source": "APPROVED_LEAVE",
                        }
                    )
            return output

    @staticmethod
    async def list_temporary_beds(
        tenant_id: str, hostel_scope: str | None, hostel_id: str | None
    ) -> list[dict]:
        hid = _resolve_hostel(hostel_scope, hostel_id)
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(HostelBedTemporaryAvailability, HostelSeat, HostelRoom)
                    .join(HostelSeat, HostelSeat.id == HostelBedTemporaryAvailability.seat_id)
                    .outerjoin(HostelRoom, HostelRoom.id == HostelSeat.room_id)
                    .where(
                        HostelBedTemporaryAvailability.institution_id == tenant_id,
                        HostelBedTemporaryAvailability.hostel_id == hid,
                    )
                    .order_by(HostelBedTemporaryAvailability.valid_from)
                )
            ).all()
            return [
                {
                    "id": row.id,
                    "hostel_id": row.hostel_id,
                    "seat_id": row.seat_id,
                    "seat_code": seat.seat_code,
                    "room_number": room.room_number if room else None,
                    "student_id": row.student_id,
                    "leave_record_id": row.leave_record_id,
                    "source": "APPROVED_LEAVE" if row.leave_record_id else "VACANT",
                    "valid_from": row.valid_from,
                    "valid_until": row.valid_until,
                    "reason": row.reason,
                    "status": row.status,
                    "approved_by": row.approved_by,
                    "approved_at": row.approved_at,
                }
                for row, seat, room in rows
            ]

    @staticmethod
    async def request_temporary_bed(
        tenant_id: str, hostel_scope: str | None, actor_id: str, data: dict
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            seat = await _get_scoped(
                session, HostelSeat, tenant_id, hostel_scope, data["seat_id"], "SEAT_NOT_FOUND"
            )
            if data["valid_until"] <= data["valid_from"]:
                raise ValueError("INVALID_BED_WINDOW")
            if await _overlapping_guest_allocation(
                session, tenant_id, seat.id, data["valid_from"], data["valid_until"]
            ):
                raise ValueError("BED_ALREADY_BOOKED")
            allocation = await _active_allocation_for_seat(session, tenant_id, seat.id)
            leave = None
            if allocation:
                if data.get("student_id") != allocation.student_id:
                    raise ValueError("PERMANENT_STUDENT_PROTECTED")
                leave = (
                    await session.execute(
                        select(HostelLeaveRecord).where(
                            HostelLeaveRecord.id == data.get("leave_record_id"),
                            HostelLeaveRecord.institution_id == tenant_id,
                            HostelLeaveRecord.student_id == allocation.student_id,
                        )
                    )
                ).scalar_one_or_none()
                if not _approved_leave_covers(leave, data["valid_from"], data["valid_until"]):
                    raise ValueError("APPROVED_LEAVE_REQUIRED")
            row = HostelBedTemporaryAvailability(
                id=_new_id(),
                institution_id=tenant_id,
                hostel_id=seat.hostel_id,
                seat_id=seat.id,
                student_id=allocation.student_id if allocation else None,
                leave_record_id=leave.id if leave else None,
                valid_from=data["valid_from"],
                valid_until=data["valid_until"],
                reason=data.get("reason"),
                requested_by=actor_id,
            )
            session.add(row)
            await _history(
                session,
                tenant_id,
                seat.hostel_id,
                seat.id,
                "TEMPORARY_GUEST",
                row.id,
                "REQUESTED",
                actor_id,
                to_status="PENDING",
                valid_from=row.valid_from,
                valid_until=row.valid_until,
                student_id=row.student_id,
                remarks=row.reason,
            )
            await session.commit()
            return {
                "id": row.id,
                "hostel_id": row.hostel_id,
                "seat_id": row.seat_id,
                "student_id": row.student_id,
                "leave_record_id": row.leave_record_id,
                "source": "APPROVED_LEAVE" if row.leave_record_id else "VACANT",
                "valid_from": row.valid_from,
                "valid_until": row.valid_until,
                "reason": row.reason,
                "status": row.status,
                "approved_by": None,
                "approved_at": None,
            }

    @staticmethod
    async def decide_temporary_bed(
        tenant_id: str, hostel_scope: str | None, availability_id: str, actor_id: str, data: dict
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_scoped(
                session,
                HostelBedTemporaryAvailability,
                tenant_id,
                hostel_scope,
                availability_id,
                "TEMPORARY_BED_NOT_FOUND",
            )
            if row.status != "PENDING":
                raise ValueError("TEMPORARY_BED_ALREADY_DECIDED")
            row.status = data["decision"]
            row.approved_by = actor_id if data["decision"] == "APPROVED" else None
            row.approved_at = _now() if data["decision"] == "APPROVED" else None
            await _history(
                session,
                tenant_id,
                row.hostel_id,
                row.seat_id,
                "TEMPORARY_GUEST",
                row.id,
                data["decision"],
                actor_id,
                from_status="PENDING",
                to_status=row.status,
                student_id=row.student_id,
            )
            await session.commit()
            return {
                "id": row.id,
                "hostel_id": row.hostel_id,
                "seat_id": row.seat_id,
                "student_id": row.student_id,
                "leave_record_id": row.leave_record_id,
                "source": "APPROVED_LEAVE" if row.leave_record_id else "VACANT",
                "valid_from": row.valid_from,
                "valid_until": row.valid_until,
                "reason": row.reason,
                "status": row.status,
                "approved_by": row.approved_by,
                "approved_at": row.approved_at,
            }

    # ── Guest records ──────────────────────────────────────────────────────

    @staticmethod
    async def list_guests(
        tenant_id: str, hostel_scope: str | None, hostel_id: str | None
    ) -> list[dict]:
        hid = _resolve_hostel(hostel_scope, hostel_id)
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    _scoped_query(
                        select(HostelGuestRecord), HostelGuestRecord, tenant_id, hostel_scope, hid
                    ).order_by(HostelGuestRecord.arrival_at.desc())
                )
            ).scalars().all()
            return [
                {
                    "id": row.id,
                    "hostel_id": row.hostel_id,
                    "full_name": row.full_name,
                    "contact_number": row.contact_number,
                    "id_reference": row.id_reference,
                    "purpose": row.purpose,
                    "person_visited": row.person_visited,
                    "arrival_at": row.arrival_at,
                    "expected_departure_at": row.expected_departure_at,
                    "status": row.status,
                    "approved_by": row.approved_by,
                    "remarks": row.remarks,
                }
                for row in rows
            ]

    @staticmethod
    async def create_guest(
        tenant_id: str, hostel_scope: str | None, actor_id: str, data: dict
    ) -> dict:
        hid = _resolve_hostel(hostel_scope, data.get("hostel_id"))
        if hostel_scope and hostel_scope != hid:
            raise ValueError("HOSTEL_SCOPE_DENIED")
        if data["expected_departure_at"] <= data["arrival_at"]:
            raise ValueError("INVALID_GUEST_WINDOW")
        factory = get_session_factory()
        async with factory() as session:
            row = HostelGuestRecord(
                id=_new_id(),
                institution_id=tenant_id,
                hostel_id=hid,
                full_name=data["full_name"],
                contact_number=data["contact_number"],
                id_reference=data.get("id_reference"),
                purpose=data["purpose"],
                person_visited=data.get("person_visited"),
                arrival_at=data["arrival_at"],
                expected_departure_at=data["expected_departure_at"],
                remarks=data.get("remarks"),
                created_by=actor_id,
            )
            session.add(row)
            await session.commit()
            return {
                "id": row.id,
                "hostel_id": row.hostel_id,
                "full_name": row.full_name,
                "contact_number": row.contact_number,
                "id_reference": row.id_reference,
                "purpose": row.purpose,
                "person_visited": row.person_visited,
                "arrival_at": row.arrival_at,
                "expected_departure_at": row.expected_departure_at,
                "status": row.status,
                "approved_by": row.approved_by,
                "remarks": row.remarks,
            }

    @staticmethod
    async def update_guest(
        tenant_id: str, hostel_scope: str | None, guest_id: str, data: dict
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_scoped(
                session, HostelGuestRecord, tenant_id, hostel_scope, guest_id, "GUEST_NOT_FOUND"
            )
            for key in (
                "full_name",
                "contact_number",
                "id_reference",
                "purpose",
                "person_visited",
                "expected_departure_at",
                "remarks",
            ):
                if key in data:
                    setattr(row, key, data[key])
            await session.commit()
            return {
                "id": row.id,
                "hostel_id": row.hostel_id,
                "full_name": row.full_name,
                "contact_number": row.contact_number,
                "id_reference": row.id_reference,
                "purpose": row.purpose,
                "person_visited": row.person_visited,
                "arrival_at": row.arrival_at,
                "expected_departure_at": row.expected_departure_at,
                "status": row.status,
                "approved_by": row.approved_by,
                "remarks": row.remarks,
            }

    # ── Guest allocations ──────────────────────────────────────────────────

    @staticmethod
    async def _allocation_dict(session: Any, row: HostelGuestAllocation) -> dict:
        guest = (
            await session.execute(
                select(HostelGuestRecord.full_name).where(HostelGuestRecord.id == row.guest_id)
            )
        ).scalar_one_or_none()
        seat = await session.get(HostelSeat, row.seat_id)
        room = await session.get(HostelRoom, seat.room_id) if seat else None
        return {
            "id": row.id,
            "hostel_id": row.hostel_id,
            "guest_id": row.guest_id,
            "guest_name": guest,
            "seat_id": row.seat_id,
            "seat_code": seat.seat_code if seat else None,
            "room_number": room.room_number if room else None,
            "availability_id": row.availability_id,
            "valid_from": row.valid_from,
            "valid_until": row.valid_until,
            "status": row.status,
            "approved_by": row.approved_by,
            "checked_in_at": row.checked_in_at,
            "checked_out_at": row.checked_out_at,
            "remarks": row.remarks,
        }

    @staticmethod
    async def list_allocations(
        tenant_id: str,
        hostel_scope: str | None,
        hostel_id: str | None,
        status: str | None = None,
    ) -> list[dict]:
        hid = _resolve_hostel(hostel_scope, hostel_id)
        factory = get_session_factory()
        async with factory() as session:
            stmt = _scoped_query(
                select(HostelGuestAllocation), HostelGuestAllocation, tenant_id, hostel_scope, hid
            )
            if status:
                stmt = stmt.where(HostelGuestAllocation.status == status)
            rows = (await session.execute(stmt.order_by(HostelGuestAllocation.valid_from))).scalars().all()
            return [await HostelOperationsService._allocation_dict(session, row) for row in rows]

    @staticmethod
    async def create_allocation(
        tenant_id: str, hostel_scope: str | None, actor_id: str, data: dict
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            guest = await _get_scoped(
                session, HostelGuestRecord, tenant_id, hostel_scope, data["guest_id"], "GUEST_NOT_FOUND"
            )
            seat = await _get_scoped(
                session, HostelSeat, tenant_id, hostel_scope, data["seat_id"], "SEAT_NOT_FOUND"
            )
            if guest.hostel_id != seat.hostel_id:
                raise ValueError("GUEST_HOSTEL_MISMATCH")
            if data["valid_until"] <= data["valid_from"]:
                raise ValueError("INVALID_GUEST_WINDOW")
            if await _overlapping_guest_allocation(
                session, tenant_id, seat.id, data["valid_from"], data["valid_until"]
            ):
                raise ValueError("BED_ALREADY_BOOKED")

            allocation = await _active_allocation_for_seat(session, tenant_id, seat.id)
            availability = None
            if data.get("availability_id"):
                availability = (
                    await session.execute(
                        select(HostelBedTemporaryAvailability).where(
                            HostelBedTemporaryAvailability.id == data["availability_id"],
                            HostelBedTemporaryAvailability.institution_id == tenant_id,
                            HostelBedTemporaryAvailability.seat_id == seat.id,
                        )
                    )
                ).scalar_one_or_none()
                if availability is None:
                    raise ValueError("TEMPORARY_BED_NOT_FOUND")
                if availability.status != "APPROVED":
                    raise ValueError("TEMPORARY_BED_NOT_APPROVED")
                if (
                    _aware(availability.valid_from) > data["valid_from"]
                    or _aware(availability.valid_until) < data["valid_until"]
                ):
                    raise ValueError("TEMPORARY_BED_WINDOW_MISMATCH")
            if allocation:
                if availability is None:
                    raise ValueError("APPROVED_TEMPORARY_BED_REQUIRED")
                if availability.student_id != allocation.student_id:
                    raise ValueError("PERMANENT_STUDENT_PROTECTED")

            row = HostelGuestAllocation(
                id=_new_id(),
                institution_id=tenant_id,
                hostel_id=seat.hostel_id,
                guest_id=guest.id,
                seat_id=seat.id,
                availability_id=availability.id if availability else None,
                valid_from=data["valid_from"],
                valid_until=data["valid_until"],
                remarks=data.get("remarks"),
                created_by=actor_id,
            )
            session.add(row)
            await _history(
                session,
                tenant_id,
                seat.hostel_id,
                seat.id,
                "TEMPORARY_GUEST",
                row.id,
                "CREATED",
                actor_id,
                to_status="PENDING",
                valid_from=row.valid_from,
                valid_until=row.valid_until,
                guest_id=guest.id,
                remarks=row.remarks,
            )
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("BED_ALREADY_BOOKED") from None
            return await HostelOperationsService._allocation_dict(session, row)

    @staticmethod
    async def decide_allocation(
        tenant_id: str, hostel_scope: str | None, allocation_id: str, actor_id: str, data: dict
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_scoped(
                session, HostelGuestAllocation, tenant_id, hostel_scope, allocation_id, "ALLOCATION_NOT_FOUND"
            )
            if row.status != "PENDING":
                raise ValueError("GUEST_ALLOCATION_ALREADY_DECIDED")
            decision = data["decision"]
            if decision not in ("APPROVED", "CANCELLED", "EXPIRED"):
                raise ValueError("INVALID_DECISION")
            from_status = row.status
            row.status = decision
            row.approved_by = actor_id if decision == "APPROVED" else None
            guest = await session.get(HostelGuestRecord, row.guest_id)
            if guest:
                guest.approved_by = row.approved_by
            await _history(
                session,
                tenant_id,
                row.hostel_id,
                row.seat_id,
                "TEMPORARY_GUEST",
                row.id,
                decision,
                actor_id,
                from_status=from_status,
                to_status=row.status,
                guest_id=row.guest_id,
                remarks=data.get("remarks"),
                valid_from=row.valid_from,
                valid_until=row.valid_until,
            )
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("BED_ALREADY_BOOKED") from None
            return await HostelOperationsService._allocation_dict(session, row)

    @staticmethod
    async def check_in(
        tenant_id: str, hostel_scope: str | None, allocation_id: str, actor_id: str, data: dict
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_scoped(
                session, HostelGuestAllocation, tenant_id, hostel_scope, allocation_id, "ALLOCATION_NOT_FOUND"
            )
            if row.status != "APPROVED":
                raise ValueError("GUEST_ALLOCATION_NOT_APPROVED")
            row.status = "CHECKED_IN"
            row.checked_in_at = data.get("actual_arrival_at") or _now()
            row.checked_in_by = actor_id
            row.remarks = data.get("remarks") or row.remarks
            await _history(
                session,
                tenant_id,
                row.hostel_id,
                row.seat_id,
                "TEMPORARY_GUEST",
                row.id,
                "CHECKED_IN",
                actor_id,
                from_status="APPROVED",
                to_status="CHECKED_IN",
                guest_id=row.guest_id,
                remarks=data.get("remarks"),
            )
            await session.commit()
            return await HostelOperationsService._allocation_dict(session, row)

    @staticmethod
    async def check_out(
        tenant_id: str, hostel_scope: str | None, allocation_id: str, actor_id: str, data: dict
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_scoped(
                session, HostelGuestAllocation, tenant_id, hostel_scope, allocation_id, "ALLOCATION_NOT_FOUND"
            )
            if row.status != "CHECKED_IN":
                raise ValueError("GUEST_NOT_CHECKED_IN")
            row.status = "CHECKED_OUT"
            row.checked_out_at = data.get("actual_departure_at") or _now()
            row.checked_out_by = actor_id
            row.remarks = data.get("remarks") or row.remarks
            if row.availability_id:
                availability = await session.get(HostelBedTemporaryAvailability, row.availability_id)
                if availability and availability.status in ("PENDING", "APPROVED"):
                    availability.status = "RELEASED"
                    await _history(
                        session,
                        tenant_id,
                        row.hostel_id,
                        row.seat_id,
                        "TEMPORARY_GUEST",
                        availability.id,
                        "RELEASED",
                        actor_id,
                        from_status=availability.status,
                        to_status="RELEASED",
                        guest_id=row.guest_id,
                    )
            guest = await session.get(HostelGuestRecord, row.guest_id)
            if guest:
                guest.status = "CHECKED_OUT"
            await _history(
                session,
                tenant_id,
                row.hostel_id,
                row.seat_id,
                "TEMPORARY_GUEST",
                row.id,
                "CHECKED_OUT",
                actor_id,
                from_status="CHECKED_IN",
                to_status="CHECKED_OUT",
                guest_id=row.guest_id,
                remarks=data.get("remarks"),
            )
            await session.commit()
            return await HostelOperationsService._allocation_dict(session, row)

    @staticmethod
    async def expire(
        tenant_id: str, hostel_scope: str | None, allocation_id: str, actor_id: str
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_scoped(
                session, HostelGuestAllocation, tenant_id, hostel_scope, allocation_id, "ALLOCATION_NOT_FOUND"
            )
            if row.status in ("CHECKED_OUT", "EXPIRED", "CANCELLED"):
                raise ValueError("GUEST_ALLOCATION_ALREADY_CLOSED")
            from_status = row.status
            row.status = "EXPIRED"
            if row.availability_id:
                availability = await session.get(HostelBedTemporaryAvailability, row.availability_id)
                if availability and availability.status in ("PENDING", "APPROVED"):
                    availability.status = "EXPIRED"
            await _history(
                session,
                tenant_id,
                row.hostel_id,
                row.seat_id,
                "TEMPORARY_GUEST",
                row.id,
                "EXPIRED",
                actor_id,
                from_status=from_status,
                to_status="EXPIRED",
                guest_id=row.guest_id,
            )
            await session.commit()
            return await HostelOperationsService._allocation_dict(session, row)

    # ── Dashboard + reports ────────────────────────────────────────────────

    @staticmethod
    async def operations_dashboard(
        tenant_id: str, hostel_scope: str | None, hostel_id: str | None, day: date
    ) -> dict:
        hid = _resolve_hostel(hostel_scope, hostel_id)
        attendance = await HostelOperationsService.attendance_dashboard(tenant_id, hostel_scope, hid, day)
        factory = get_session_factory()
        now = _now()
        async with factory() as session:
            seats = (
                await session.execute(
                    select(HostelSeat, HostelRoom)
                    .join(HostelRoom, HostelRoom.id == HostelSeat.room_id)
                    .where(HostelSeat.institution_id == tenant_id, HostelSeat.hostel_id == hid)
                )
            ).all()
            occupied_seats = set(
                (
                    await session.execute(
                        select(HostelAllocation.seat_id).where(
                            HostelAllocation.institution_id == tenant_id,
                            HostelAllocation.hostel_id == hid,
                            HostelAllocation.status == "ACTIVE",
                        )
                    )
                ).scalars().all()
            )
            guest_seats = set(
                (
                    await session.execute(
                        select(HostelGuestAllocation.seat_id).where(
                            HostelGuestAllocation.institution_id == tenant_id,
                            HostelGuestAllocation.hostel_id == hid,
                            HostelGuestAllocation.status == "CHECKED_IN",
                        )
                    )
                ).scalars().all()
            )
            current_guests = (
                await session.execute(
                    select(func.count()).select_from(HostelGuestAllocation).where(
                        HostelGuestAllocation.institution_id == tenant_id,
                        HostelGuestAllocation.hostel_id == hid,
                        HostelGuestAllocation.status == "CHECKED_IN",
                    )
                )
            ).scalar_one()
            expected_checkouts = (
                await session.execute(
                    select(func.count()).select_from(HostelGuestAllocation).where(
                        HostelGuestAllocation.institution_id == tenant_id,
                        HostelGuestAllocation.hostel_id == hid,
                        HostelGuestAllocation.status == "CHECKED_IN",
                        HostelGuestAllocation.valid_until >= now,
                        HostelGuestAllocation.valid_until <= _end_of_day(day),
                    )
                )
            ).scalar_one()
            overdue = (
                await session.execute(
                    select(func.count()).select_from(HostelGuestAllocation).where(
                        HostelGuestAllocation.institution_id == tenant_id,
                        HostelGuestAllocation.hostel_id == hid,
                        HostelGuestAllocation.status == "CHECKED_IN",
                        HostelGuestAllocation.valid_until < now,
                    )
                )
            ).scalar_one()
            room_map: dict[str, dict] = {}
            available = 0
            for seat, room in seats:
                entry = room_map.setdefault(
                    room.id,
                    {
                        "room": room.room_number,
                        "total": 0,
                        "permanent": 0,
                        "temporary": 0,
                        "available": 0,
                        "unavailable": 0,
                    },
                )
                entry["total"] += 1
                if seat.id in occupied_seats:
                    entry["permanent"] += 1
                elif seat.id in guest_seats:
                    entry["temporary"] += 1
                elif seat.status != "AVAILABLE":
                    entry["unavailable"] += 1
                else:
                    entry["available"] += 1
                    available += 1
            return {
                "total_students": attendance["total_students"],
                "present": attendance["present"],
                "absent": attendance["absent"],
                "on_leave": attendance["on_leave"],
                "available_beds": available,
                "temporary_beds": len(guest_seats),
                "current_guests": current_guests,
                "expected_checkouts": expected_checkouts,
                "overdue_checkouts": overdue,
                "room_occupancy": sorted(room_map.values(), key=lambda item: item["room"]),
            }

    @staticmethod
    async def attendance_report(
        tenant_id: str,
        hostel_scope: str | None,
        hostel_id: str | None,
        start: date,
        end: date,
        student_id: str | None = None,
    ) -> dict:
        hid = _resolve_hostel(hostel_scope, hostel_id)
        factory = get_session_factory()
        async with factory() as session:
            stmt = select(HostelAttendance, User).join(User, User.id == HostelAttendance.student_id).where(
                HostelAttendance.institution_id == tenant_id,
                HostelAttendance.hostel_id == hid,
                HostelAttendance.attendance_date >= start,
                HostelAttendance.attendance_date <= end,
            )
            if student_id:
                stmt = stmt.where(HostelAttendance.student_id == student_id)
            rows = (await session.execute(stmt.order_by(HostelAttendance.attendance_date))).all()
            data = [
                {
                    "student_id": row.student_id,
                    "student_name": user.name,
                    "date": row.attendance_date.isoformat(),
                    "status": row.status,
                    "check_in_at": _iso(row.check_in_at),
                    "check_out_at": _iso(row.check_out_at),
                    "remarks": row.remarks,
                }
                for row, user in rows
            ]
            summary: dict[str, int] = {}
            for item in data:
                summary[item["status"]] = summary.get(item["status"], 0) + 1
            return {"rows": data, "summary": summary}

    @staticmethod
    async def simple_report(
        tenant_id: str, hostel_scope: str | None, hostel_id: str | None, report: str
    ) -> dict:
        hid = _resolve_hostel(hostel_scope, hostel_id)
        factory = get_session_factory()
        async with factory() as session:
            if report == "guests":
                rows = (
                    await session.execute(
                        _scoped_query(
                            select(HostelGuestRecord), HostelGuestRecord, tenant_id, hostel_scope, hid
                        ).order_by(HostelGuestRecord.arrival_at)
                    )
                ).scalars().all()
                data = [
                    {
                        "guest": row.full_name,
                        "contact": row.contact_number,
                        "id_reference": row.id_reference,
                        "purpose": row.purpose,
                        "arrival_at": _iso(row.arrival_at),
                        "expected_departure_at": _iso(row.expected_departure_at),
                        "status": row.status,
                    }
                    for row in rows
                ]
            elif report == "checkins":
                rows = (
                    await session.execute(
                        _scoped_query(
                            select(HostelGuestAllocation, HostelGuestRecord)
                            .join(HostelGuestRecord, HostelGuestRecord.id == HostelGuestAllocation.guest_id),
                            HostelGuestAllocation,
                            tenant_id,
                            hostel_scope,
                            hid,
                        )
                    )
                ).all()
                data = [
                    {
                        "guest": guest.full_name,
                        "status": allocation.status,
                        "valid_from": _iso(allocation.valid_from),
                        "valid_until": _iso(allocation.valid_until),
                        "checked_in_at": _iso(allocation.checked_in_at),
                        "checked_out_at": _iso(allocation.checked_out_at),
                    }
                    for allocation, guest in rows
                ]
            elif report == "temporary_allocations":
                rows = (
                    await session.execute(
                        select(HostelBedAllocationHistory).where(
                            HostelBedAllocationHistory.institution_id == tenant_id,
                            HostelBedAllocationHistory.hostel_id == hid,
                            HostelBedAllocationHistory.allocation_type == "TEMPORARY_GUEST",
                        ).order_by(HostelBedAllocationHistory.created_at)
                    )
                ).scalars().all()
                data = [
                    {
                        "seat_id": row.seat_id,
                        "reference_id": row.reference_id,
                        "action": row.action,
                        "from_status": row.from_status,
                        "to_status": row.to_status,
                        "actor_id": row.actor_id,
                        "created_at": _iso(row.created_at),
                    }
                    for row in rows
                ]
            elif report == "room_occupancy":
                dashboard = await HostelOperationsService.operations_dashboard(
                    tenant_id, hostel_scope, hid, date.today()
                )
                data = dashboard["room_occupancy"]
            else:  # bed_utilization
                rows = (
                    await session.execute(
                        select(HostelSeat, HostelRoom, HostelGuestAllocation)
                        .join(HostelRoom, HostelRoom.id == HostelSeat.room_id)
                        .outerjoin(
                            HostelGuestAllocation,
                            (HostelGuestAllocation.seat_id == HostelSeat.id)
                            & (HostelGuestAllocation.status.in_(("CHECKED_IN", "CHECKED_OUT"))),
                        )
                        .where(HostelSeat.institution_id == tenant_id, HostelSeat.hostel_id == hid)
                    )
                ).all()
                data = [
                    {
                        "room": room.room_number,
                        "seat": seat.seat_code,
                        "allocation_id": allocation.id if allocation else None,
                        "status": allocation.status if allocation else seat.status,
                        "valid_from": _iso(allocation.valid_from) if allocation else None,
                        "valid_until": _iso(allocation.valid_until) if allocation else None,
                    }
                    for seat, room, allocation in rows
                ]
            return {"rows": data, "summary": {"count": len(data)}}
