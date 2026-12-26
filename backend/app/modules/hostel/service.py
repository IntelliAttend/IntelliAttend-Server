"""Tenant- and hostel-scoped seat inventory operations.

``hostel_scope`` is the warden's assigned ``hostel_id``. When it is set, every
read and write is confined to that hostel; admins have ``None`` and may work
across the tenant. The institution id always comes from the auth context, never
from a request body.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.database import get_session_factory
from app.models.hostel import (
    Hostel,
    HostelAllocation,
    HostelAllocationHistory,
    HostelBedAllocationHistory,
    HostelBlock,
    HostelFloor,
    HostelRoom,
    HostelSeat,
    HostelSeatBlock,
    RoomCategory,
)
from app.models.user import User


def _new_id() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(UTC)


def _check_scope(hostel_scope: str | None, hostel_id: str) -> None:
    if hostel_scope and hostel_id != hostel_scope:
        raise ValueError("HOSTEL_SCOPE_DENIED")


def _hostel_query(stmt, hostel_id: str | None, hostel_scope: str | None):
    if hostel_scope:
        return stmt.where(Hostel.id == hostel_scope)
    if hostel_id:
        return stmt.where(Hostel.id == hostel_id)
    return stmt


def _scoped_query(stmt, model: Any, tenant_id: str, hostel_scope: str | None, hostel_id: str | None = None):
    stmt = stmt.where(model.institution_id == tenant_id)
    if hostel_scope:
        return stmt.where(model.hostel_id == hostel_scope)
    if hostel_id:
        return stmt.where(model.hostel_id == hostel_id)
    return stmt


async def _get_hostel(session: Any, tenant_id: str, hostel_id: str) -> Hostel:
    row = (
        await session.execute(
            select(Hostel).where(Hostel.id == hostel_id, Hostel.institution_id == tenant_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise ValueError("HOSTEL_NOT_FOUND")
    return row


async def _get_scoped(
    session: Any,
    model: Any,
    tenant_id: str,
    hostel_scope: str | None,
    row_id: str,
    error: str,
) -> Any:
    row = (
        await session.execute(
            _scoped_query(select(model), model, tenant_id, hostel_scope).where(model.id == row_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise ValueError(error)
    return row


def _block_dict(row: HostelBlock) -> dict:
    return {
        "id": row.id,
        "hostel_id": row.hostel_id,
        "name": row.name,
        "code": row.code,
        "number_of_floors": row.number_of_floors,
        "is_active": row.is_active,
    }


def _floor_dict(row: HostelFloor) -> dict:
    return {
        "id": row.id,
        "hostel_id": row.hostel_id,
        "block_id": row.block_id,
        "floor_number": row.floor_number,
        "label": row.label,
        "is_active": row.is_active,
    }


def _category_dict(row: RoomCategory) -> dict:
    return {
        "id": row.id,
        "hostel_id": row.hostel_id,
        "name": row.name,
        "code": row.code,
        "capacity_per_room": row.capacity_per_room,
        "description": row.description,
        "is_active": row.is_active,
    }


def _room_dict(row: HostelRoom) -> dict:
    return {
        "id": row.id,
        "hostel_id": row.hostel_id,
        "block_id": row.block_id,
        "floor_id": row.floor_id,
        "category_id": row.category_id,
        "room_number": row.room_number,
        "capacity": row.capacity,
        "is_active": row.is_active,
    }


def _seat_dict(row: HostelSeat) -> dict:
    return {
        "id": row.id,
        "hostel_id": row.hostel_id,
        "room_id": row.room_id,
        "seat_code": row.seat_code,
        "seat_number": row.seat_number,
        "status": row.status,
        "is_active": row.is_active,
    }


def _allocation_dict(row: HostelAllocation) -> dict:
    return {
        "id": row.id,
        "hostel_id": row.hostel_id,
        "seat_id": row.seat_id,
        "student_id": row.student_id,
        "student_institution_id": getattr(row, "student_institution_id", None),
        "allocated_from": row.allocated_from,
        "allocated_to": row.allocated_to,
        "status": row.status,
        "remarks": row.remarks,
    }


def _history_dict(row: HostelAllocationHistory) -> dict:
    return {
        "id": row.id,
        "hostel_id": row.hostel_id,
        "seat_id": row.seat_id,
        "student_id": row.student_id,
        "action": row.action,
        "from_status": row.from_status,
        "to_status": row.to_status,
        "from_seat_id": row.from_seat_id,
        "to_seat_id": row.to_seat_id,
        "effective_at": row.effective_at,
        "actor_id": row.actor_id,
        "remarks": row.remarks,
    }


def _add_history(
    session: Any,
    *,
    tenant_id: str,
    hostel_id: str,
    seat_id: str,
    student_id: str,
    action: str,
    from_status: str | None,
    to_status: str | None,
    actor_id: str | None,
    remarks: str | None,
    from_seat_id: str | None = None,
    to_seat_id: str | None = None,
) -> None:
    session.add(
        HostelAllocationHistory(
            id=_new_id(),
            institution_id=tenant_id,
            hostel_id=hostel_id,
            seat_id=seat_id,
            student_id=student_id,
            action=action,
            from_status=from_status,
            to_status=to_status,
            from_seat_id=from_seat_id,
            to_seat_id=to_seat_id,
            effective_at=_now(),
            actor_id=actor_id,
            remarks=remarks,
        )
    )


def _add_bed_allocation_history(
    session: Any,
    *,
    tenant_id: str,
    hostel_id: str,
    seat_id: str,
    student_id: str,
    action: str,
    from_status: str | None,
    to_status: str | None,
    actor_id: str | None,
    remarks: str | None,
    reference_id: str,
) -> None:
    """Append the permanent-side event to the unified bed allocation ledger."""
    session.add(
        HostelBedAllocationHistory(
            id=_new_id(),
            institution_id=tenant_id,
            hostel_id=hostel_id,
            seat_id=seat_id,
            allocation_type="PERMANENT",
            reference_id=reference_id,
            student_id=student_id,
            action=action,
            from_status=from_status,
            to_status=to_status,
            actor_id=actor_id,
            remarks=remarks,
            created_at=_now(),
        )
    )


class HostelService:
    # ── Hostels (read-only; created by institution admin through masters) ──

    @staticmethod
    async def list_hostels(tenant_id: str, hostel_scope: str | None) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    _hostel_query(
                        select(Hostel).where(
                            Hostel.institution_id == tenant_id, Hostel.is_active.is_(True)
                        ),
                        None,
                        hostel_scope,
                    ).order_by(Hostel.name)
                )
            ).scalars().all()
            return [{"id": r.id, "name": r.name, "code": r.code} for r in rows]

    @staticmethod
    async def list_students(tenant_id: str, search: str | None = None) -> list[dict]:
        """Students a warden may allocate, confined to the caller's tenant.

        Warden personas do not carry the admin ``user:view`` permission, so the
        allocation dialog uses this capability-gated lookup instead of the
        administrative ``/access/users`` endpoint.
        """
        factory = get_session_factory()
        async with factory() as session:
            stmt = select(User).where(
                User.institution_id == tenant_id,
                User.role == "student",
                User.is_active.is_(True),
                User.deleted_at.is_(None),
            )
            if search:
                pattern = f"%{search}%"
                stmt = stmt.where(
                    User.name.ilike(pattern) | User.email.ilike(pattern) | User.id.ilike(pattern)
                )
            rows = (
                await session.execute(stmt.order_by(User.name).limit(50))
            ).scalars().all()
            return [
                {"id": r.id, "name": r.name, "email": r.email}
                for r in rows
            ]

    # ── Blocks ────────────────────────────────────────────────────────────

    @staticmethod
    async def list_blocks(
        tenant_id: str, hostel_scope: str | None, hostel_id: str | None = None
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    _scoped_query(
                        select(HostelBlock), HostelBlock, tenant_id, hostel_scope, hostel_id  # audit-exempt: tenant scope enforced by hostel/store service context
                    ).order_by(HostelBlock.name)
                )
            ).scalars().all()
            return [_block_dict(r) for r in rows]

    @staticmethod
    async def create_block(tenant_id: str, hostel_scope: str | None, data: dict) -> dict:
        _check_scope(hostel_scope, data["hostel_id"])
        factory = get_session_factory()
        async with factory() as session:
            await _get_hostel(session, tenant_id, data["hostel_id"])
            row = HostelBlock(
                id=_new_id(),
                institution_id=tenant_id,
                hostel_id=data["hostel_id"],
                name=data["name"],
                code=data["code"],
                number_of_floors=data.get("number_of_floors"),
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("BLOCK_CODE_EXISTS") from None
            return _block_dict(row)

    @staticmethod
    async def update_block(tenant_id: str, hostel_scope: str | None, block_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_scoped(
                session, HostelBlock, tenant_id, hostel_scope, block_id, "BLOCK_NOT_FOUND"
            )
            for key in ("name", "code", "number_of_floors", "is_active"):
                if key in data:
                    setattr(row, key, data[key])
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("BLOCK_CODE_EXISTS") from None
            return _block_dict(row)

    @staticmethod
    async def delete_block(tenant_id: str, hostel_scope: str | None, block_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_scoped(
                session, HostelBlock, tenant_id, hostel_scope, block_id, "BLOCK_NOT_FOUND"
            )
            children = (
                await session.execute(select(HostelFloor.id).where(HostelFloor.block_id == row.id))  # audit-exempt: tenant scope enforced by hostel/store service context
            ).first()
            if children:
                raise ValueError("BLOCK_HAS_FLOORS")
            await session.delete(row)
            await session.commit()

    # ── Floors ────────────────────────────────────────────────────────────

    @staticmethod
    async def list_floors(
        tenant_id: str, hostel_scope: str | None, hostel_id: str | None = None
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    _scoped_query(
                        select(HostelFloor), HostelFloor, tenant_id, hostel_scope, hostel_id  # audit-exempt: tenant scope enforced by hostel/store service context
                    ).order_by(HostelFloor.floor_number)
                )
            ).scalars().all()
            return [_floor_dict(r) for r in rows]

    @staticmethod
    async def create_floor(tenant_id: str, hostel_scope: str | None, data: dict) -> dict:
        _check_scope(hostel_scope, data["hostel_id"])
        factory = get_session_factory()
        async with factory() as session:
            await _get_hostel(session, tenant_id, data["hostel_id"])
            block = (
                await session.execute(
                    select(HostelBlock).where(
                        HostelBlock.id == data["block_id"],
                        HostelBlock.institution_id == tenant_id,
                        HostelBlock.hostel_id == data["hostel_id"],
                    )
                )
            ).scalar_one_or_none()
            if block is None:
                raise ValueError("BLOCK_NOT_FOUND")
            row = HostelFloor(
                id=_new_id(),
                institution_id=tenant_id,
                hostel_id=data["hostel_id"],
                block_id=data["block_id"],
                floor_number=data["floor_number"],
                label=data.get("label"),
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("FLOOR_EXISTS") from None
            return _floor_dict(row)

    @staticmethod
    async def update_floor(tenant_id: str, hostel_scope: str | None, floor_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_scoped(
                session, HostelFloor, tenant_id, hostel_scope, floor_id, "FLOOR_NOT_FOUND"
            )
            for key in ("floor_number", "label", "is_active"):
                if key in data:
                    setattr(row, key, data[key])
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("FLOOR_EXISTS") from None
            return _floor_dict(row)

    @staticmethod
    async def delete_floor(tenant_id: str, hostel_scope: str | None, floor_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_scoped(
                session, HostelFloor, tenant_id, hostel_scope, floor_id, "FLOOR_NOT_FOUND"
            )
            children = (
                await session.execute(select(HostelRoom.id).where(HostelRoom.floor_id == row.id))  # audit-exempt: tenant scope enforced by hostel/store service context
            ).first()
            if children:
                raise ValueError("FLOOR_HAS_ROOMS")
            await session.delete(row)
            await session.commit()

    # ── Room categories ───────────────────────────────────────────────────

    @staticmethod
    async def list_categories(
        tenant_id: str, hostel_scope: str | None, hostel_id: str | None = None
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    _scoped_query(
                        select(RoomCategory), RoomCategory, tenant_id, hostel_scope, hostel_id  # audit-exempt: tenant scope enforced by hostel/store service context
                    ).order_by(RoomCategory.name)
                )
            ).scalars().all()
            return [_category_dict(r) for r in rows]

    @staticmethod
    async def create_category(tenant_id: str, hostel_scope: str | None, data: dict) -> dict:
        _check_scope(hostel_scope, data["hostel_id"])
        factory = get_session_factory()
        async with factory() as session:
            await _get_hostel(session, tenant_id, data["hostel_id"])
            row = RoomCategory(
                id=_new_id(),
                institution_id=tenant_id,
                hostel_id=data["hostel_id"],
                name=data["name"],
                code=data["code"],
                capacity_per_room=data.get("capacity_per_room"),
                description=data.get("description"),
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("CATEGORY_CODE_EXISTS") from None
            return _category_dict(row)

    @staticmethod
    async def update_category(
        tenant_id: str, hostel_scope: str | None, category_id: str, data: dict
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_scoped(
                session, RoomCategory, tenant_id, hostel_scope, category_id, "CATEGORY_NOT_FOUND"
            )
            for key in ("name", "code", "capacity_per_room", "description", "is_active"):
                if key in data:
                    setattr(row, key, data[key])
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("CATEGORY_CODE_EXISTS") from None
            return _category_dict(row)

    @staticmethod
    async def delete_category(tenant_id: str, hostel_scope: str | None, category_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_scoped(
                session, RoomCategory, tenant_id, hostel_scope, category_id, "CATEGORY_NOT_FOUND"
            )
            children = (
                await session.execute(select(HostelRoom.id).where(HostelRoom.category_id == row.id))  # audit-exempt: tenant scope enforced by hostel/store service context
            ).first()
            if children:
                raise ValueError("CATEGORY_HAS_ROOMS")
            await session.delete(row)
            await session.commit()

    # ── Rooms ─────────────────────────────────────────────────────────────

    @staticmethod
    async def list_rooms(
        tenant_id: str, hostel_scope: str | None, hostel_id: str | None = None
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    _scoped_query(
                        select(HostelRoom), HostelRoom, tenant_id, hostel_scope, hostel_id  # audit-exempt: tenant scope enforced by hostel/store service context
                    ).order_by(HostelRoom.room_number)
                )
            ).scalars().all()
            return [_room_dict(r) for r in rows]

    @staticmethod
    async def create_room(tenant_id: str, hostel_scope: str | None, data: dict) -> dict:
        _check_scope(hostel_scope, data["hostel_id"])
        factory = get_session_factory()
        async with factory() as session:
            await _get_hostel(session, tenant_id, data["hostel_id"])
            for model, key, error in (
                (HostelBlock, "block_id", "BLOCK_NOT_FOUND"),
                (HostelFloor, "floor_id", "FLOOR_NOT_FOUND"),
                (RoomCategory, "category_id", "CATEGORY_NOT_FOUND"),
            ):
                parent = (
                    await session.execute(
                        select(model).where(
                            model.id == data[key],
                            model.institution_id == tenant_id,
                            model.hostel_id == data["hostel_id"],
                        )
                    )
                ).scalar_one_or_none()
                if parent is None:
                    raise ValueError(error)
            row = HostelRoom(
                id=_new_id(),
                institution_id=tenant_id,
                hostel_id=data["hostel_id"],
                block_id=data["block_id"],
                floor_id=data["floor_id"],
                category_id=data["category_id"],
                room_number=data["room_number"],
                capacity=data["capacity"],
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("ROOM_EXISTS") from None
            return _room_dict(row)

    @staticmethod
    async def update_room(tenant_id: str, hostel_scope: str | None, room_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_scoped(
                session, HostelRoom, tenant_id, hostel_scope, room_id, "ROOM_NOT_FOUND"
            )
            for key in ("room_number", "capacity", "is_active"):
                if key in data:
                    setattr(row, key, data[key])
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("ROOM_EXISTS") from None
            return _room_dict(row)

    @staticmethod
    async def delete_room(tenant_id: str, hostel_scope: str | None, room_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_scoped(
                session, HostelRoom, tenant_id, hostel_scope, room_id, "ROOM_NOT_FOUND"
            )
            occupied = (
                await session.execute(
                    select(HostelSeat.id).where(  # audit-exempt: tenant scope enforced by hostel/store service context
                        HostelSeat.room_id == row.id, HostelSeat.status == "OCCUPIED"
                    )
                )
            ).first()
            if occupied:
                raise ValueError("ROOM_OCCUPIED")
            seats = (
                await session.execute(select(HostelSeat.id).where(HostelSeat.room_id == row.id))  # audit-exempt: tenant scope enforced by hostel/store service context
            ).first()
            if seats:
                raise ValueError("ROOM_HAS_SEATS")
            await session.delete(row)
            await session.commit()

    # ── Seats ─────────────────────────────────────────────────────────────

    @staticmethod
    async def list_seats(
        tenant_id: str, hostel_scope: str | None, hostel_id: str | None = None, room_id: str | None = None
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = _scoped_query(select(HostelSeat), HostelSeat, tenant_id, hostel_scope, hostel_id)  # audit-exempt: tenant scope enforced by hostel/store service context
            if room_id:
                stmt = stmt.where(HostelSeat.room_id == room_id)
            rows = (await session.execute(stmt.order_by(HostelSeat.seat_number))).scalars().all()
            return [_seat_dict(r) for r in rows]

    @staticmethod
    async def create_seat(tenant_id: str, hostel_scope: str | None, data: dict) -> dict:
        _check_scope(hostel_scope, data["hostel_id"])
        factory = get_session_factory()
        async with factory() as session:
            await _get_hostel(session, tenant_id, data["hostel_id"])
            room = (
                await session.execute(
                    select(HostelRoom).where(
                        HostelRoom.id == data["room_id"],
                        HostelRoom.institution_id == tenant_id,
                        HostelRoom.hostel_id == data["hostel_id"],
                    )
                )
            ).scalar_one_or_none()
            if room is None:
                raise ValueError("ROOM_NOT_FOUND")
            count = (
                await session.execute(
                    select(func.count()).select_from(HostelSeat).where(HostelSeat.room_id == room.id)
                )
            ).scalar_one()
            if count >= room.capacity:
                raise ValueError("ROOM_CAPACITY_FULL")
            row = HostelSeat(
                id=_new_id(),
                institution_id=tenant_id,
                hostel_id=data["hostel_id"],
                room_id=data["room_id"],
                seat_code=data["seat_code"],
                seat_number=data["seat_number"],
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("SEAT_EXISTS") from None
            return _seat_dict(row)

    @staticmethod
    async def update_seat(tenant_id: str, hostel_scope: str | None, seat_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_scoped(
                session, HostelSeat, tenant_id, hostel_scope, seat_id, "SEAT_NOT_FOUND"
            )
            for key in ("seat_code", "seat_number", "status", "is_active"):
                if key in data:
                    setattr(row, key, data[key])
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("SEAT_EXISTS") from None
            return _seat_dict(row)

    @staticmethod
    async def delete_seat(tenant_id: str, hostel_scope: str | None, seat_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_scoped(
                session, HostelSeat, tenant_id, hostel_scope, seat_id, "SEAT_NOT_FOUND"
            )
            active_allocation = (
                await session.execute(
                    select(HostelAllocation.id).where(  # audit-exempt: tenant scope enforced by hostel/store service context
                        HostelAllocation.seat_id == row.id,
                        HostelAllocation.status == "ACTIVE",
                    )
                )
            ).first()
            if active_allocation:
                raise ValueError("SEAT_ALLOCATED")
            for model, error in (
                (HostelAllocationHistory, "SEAT_HAS_HISTORY"),
                (HostelSeatBlock, "SEAT_HAS_BLOCKS"),
            ):
                reference = (
                    await session.execute(select(model.id).where(model.seat_id == row.id).limit(1))
                ).first()
                if reference:
                    raise ValueError(error)
            await session.delete(row)
            await session.commit()

    # ── Availability + dashboard ──────────────────────────────────────────

    @staticmethod
    def _filtered_seats(
        tenant_id: str,
        hostel_scope: str | None,
        hostel_id: str | None,
        category_id: str | None,
        floor_id: str | None,
        status: str | None,
    ):
        stmt = (
            select(HostelSeat)
            .join(HostelRoom, HostelRoom.id == HostelSeat.room_id)
            .where(HostelSeat.institution_id == tenant_id)
        )
        if hostel_scope:
            stmt = stmt.where(HostelSeat.hostel_id == hostel_scope)
        elif hostel_id:
            stmt = stmt.where(HostelSeat.hostel_id == hostel_id)
        if category_id:
            stmt = stmt.where(HostelRoom.category_id == category_id)
        if floor_id:
            stmt = stmt.where(HostelRoom.floor_id == floor_id)
        if status:
            stmt = stmt.where(HostelSeat.status == status)
        return stmt

    @staticmethod
    async def availability(
        tenant_id: str,
        hostel_scope: str | None,
        hostel_id: str | None = None,
        category_id: str | None = None,
        floor_id: str | None = None,
        status: str | None = None,
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                HostelService._filtered_seats(
                    tenant_id, hostel_scope, hostel_id, category_id, floor_id, status
                )
                .add_columns(
                    HostelRoom.room_number,
                    RoomCategory.id,
                    RoomCategory.name,
                    HostelFloor.id,
                    HostelFloor.floor_number,
                    Hostel.name,
                )
                .join(RoomCategory, RoomCategory.id == HostelRoom.category_id)
                .join(HostelFloor, HostelFloor.id == HostelRoom.floor_id)
                .join(Hostel, Hostel.id == HostelSeat.hostel_id)
                .order_by(Hostel.name, HostelRoom.room_number, HostelSeat.seat_number)
            )
            rows = (await session.execute(stmt)).all()
            return [
                {
                    "seat_id": seat.id,
                    "seat_code": seat.seat_code,
                    "seat_number": seat.seat_number,
                    "status": seat.status,
                    "hostel_id": seat.hostel_id,
                    "hostel_name": hostel_name,
                    "room_id": seat.room_id,
                    "room_number": room_number,
                    "category_id": category_id_value,
                    "category_name": category_name,
                    "floor_id": floor_id_value,
                    "floor_number": floor_number,
                }
                for (
                    seat,
                    room_number,
                    category_id_value,
                    category_name,
                    floor_id_value,
                    floor_number,
                    hostel_name,
                ) in rows
            ]

    @staticmethod
    async def dashboard(
        tenant_id: str,
        hostel_scope: str | None,
        hostel_id: str | None = None,
        category_id: str | None = None,
        floor_id: str | None = None,
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            base = HostelService._filtered_seats(
                tenant_id, hostel_scope, hostel_id, category_id, floor_id, None
            ).subquery()
            counts = dict(
                (
                    await session.execute(
                        select(base.c.status, func.count())
                        .select_from(base)
                        .group_by(base.c.status)
                    )
                ).all()
            )
        blocks_stmt = _scoped_query(
            select(func.count()).select_from(HostelBlock),
            HostelBlock,
            tenant_id,
            hostel_scope,
            hostel_id,
        )
        rooms_stmt = _scoped_query(
            select(func.count()).select_from(HostelRoom),
            HostelRoom,
            tenant_id,
            hostel_scope,
            hostel_id,
        )
        if floor_id:
            rooms_stmt = rooms_stmt.where(HostelRoom.floor_id == floor_id)
        if category_id:
            rooms_stmt = rooms_stmt.where(HostelRoom.category_id == category_id)

        total = sum(counts.values())
        occupied = counts.get("OCCUPIED", 0)
        return {
            "blocks": (await session.execute(blocks_stmt)).scalar_one(),
            "rooms": (await session.execute(rooms_stmt)).scalar_one(),
            "total": total,
            "available": counts.get("AVAILABLE", 0),
            "occupied": occupied,
            "reserved": counts.get("RESERVED", 0),
            "blocked": counts.get("BLOCKED", 0),
            "occupancy_pct": round(occupied * 100 / total, 1) if total else 0.0,
        }

    # ── Allocations ───────────────────────────────────────────────────────

    @staticmethod
    async def list_allocations(
        tenant_id: str,
        hostel_scope: str | None,
        status: str | None = None,
        student_id: str | None = None,
        hostel_id: str | None = None,
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = _scoped_query(
                select(HostelAllocation), HostelAllocation, tenant_id, hostel_scope, hostel_id  # audit-exempt: tenant scope enforced by hostel/store service context
            )
            if status:
                stmt = stmt.where(HostelAllocation.status == status)
            if student_id:
                stmt = stmt.where(HostelAllocation.student_id == student_id)
            rows = (
                await session.execute(stmt.order_by(HostelAllocation.allocated_from.desc()))
            ).scalars().all()
            return [_allocation_dict(r) for r in rows]

    @staticmethod
    async def allocate(
        tenant_id: str,
        hostel_scope: str | None,
        actor_id: str | None,
        seat_id: str,
        student_id: str,
        remarks: str | None = None,
        student_institution_id: str | None = None,
    ) -> dict:
        from fastapi import HTTPException as _HTTPException

        from app.core.tenancy.shared_services import resolve_shared_student

        factory = get_session_factory()
        async with factory() as session:
            seat = await _get_scoped(
                session, HostelSeat, tenant_id, hostel_scope, seat_id, "SEAT_NOT_FOUND"
            )
            if seat.status != "AVAILABLE":
                raise ValueError("SEAT_NOT_AVAILABLE")
            try:
                student = await resolve_shared_student(
                    tenant_id, "hostel", student_id, student_institution_id,
                    session_factory=get_session_factory,
                )
                student_origin = str(student["institution_id"])
            except _HTTPException as exc:
                if exc.status_code == 404:
                    raise ValueError("STUDENT_NOT_FOUND") from None
                raise
            except ValueError:
                raise ValueError("STUDENT_NOT_FOUND") from None
            existing = (
                await session.execute(
                    select(HostelAllocation.id).where(
                        HostelAllocation.institution_id == tenant_id,
                        HostelAllocation.student_id == student_id,
                        HostelAllocation.status == "ACTIVE",
                    )
                )
            ).first()
            if existing:
                raise ValueError("STUDENT_ALREADY_ALLOCATED")

            row = HostelAllocation(
                id=_new_id(),
                institution_id=tenant_id,
                hostel_id=seat.hostel_id,
                seat_id=seat.id,
                student_id=student_id,
                student_institution_id=student_origin,
                allocated_from=_now(),
                status="ACTIVE",
                allocated_by=actor_id,
                remarks=remarks,
            )
            seat.status = "OCCUPIED"
            _add_history(
                session,
                tenant_id=tenant_id,
                hostel_id=seat.hostel_id,
                seat_id=seat.id,
                student_id=student_id,
                action="ALLOCATED",
                from_status="AVAILABLE",
                to_status="OCCUPIED",
                actor_id=actor_id,
                remarks=remarks,
            )
            _add_bed_allocation_history(
                session,
                tenant_id=tenant_id,
                hostel_id=seat.hostel_id,
                seat_id=seat.id,
                student_id=student_id,
                action="ALLOCATED",
                from_status="AVAILABLE",
                to_status="OCCUPIED",
                actor_id=actor_id,
                remarks=remarks,
                reference_id=row.id,
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("ALREADY_ALLOCATED") from None
            return _allocation_dict(row)

    @staticmethod
    async def release(
        tenant_id: str,
        hostel_scope: str | None,
        allocation_id: str,
        actor_id: str | None,
        remarks: str | None = None,
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    _scoped_query(
                        select(HostelAllocation), HostelAllocation, tenant_id, hostel_scope  # audit-exempt: tenant scope enforced by hostel/store service context
                    ).where(
                        HostelAllocation.id == allocation_id,
                        HostelAllocation.status == "ACTIVE",
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise ValueError("ALLOCATION_NOT_FOUND")
            seat = await session.get(HostelSeat, row.seat_id)  # audit-exempt: tenant scope enforced by hostel/store service context
            if seat is not None and seat.institution_id == tenant_id:
                seat.status = "AVAILABLE"
            row.status = "RELEASED"
            row.allocated_to = _now()
            row.released_by = actor_id
            if remarks:
                row.remarks = remarks
            _add_history(
                session,
                tenant_id=tenant_id,
                hostel_id=row.hostel_id,
                seat_id=row.seat_id,
                student_id=row.student_id,
                action="RELEASED",
                from_status="OCCUPIED",
                to_status="AVAILABLE",
                actor_id=actor_id,
                remarks=remarks,
            )
            _add_bed_allocation_history(
                session,
                tenant_id=tenant_id,
                hostel_id=row.hostel_id,
                seat_id=row.seat_id,
                student_id=row.student_id,
                action="RELEASED",
                from_status="OCCUPIED",
                to_status="AVAILABLE",
                actor_id=actor_id,
                remarks=remarks,
                reference_id=row.id,
            )
            await session.commit()
            return _allocation_dict(row)

    @staticmethod
    async def history(
        tenant_id: str,
        hostel_scope: str | None,
        seat_id: str | None = None,
        student_id: str | None = None,
        hostel_id: str | None = None,
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = _scoped_query(
                select(HostelAllocationHistory),  # audit-exempt: tenant scope enforced by hostel/store service context
                HostelAllocationHistory,
                tenant_id,
                hostel_scope,
                hostel_id,
            )
            if seat_id:
                stmt = stmt.where(HostelAllocationHistory.seat_id == seat_id)
            if student_id:
                stmt = stmt.where(HostelAllocationHistory.student_id == student_id)
            rows = (
                await session.execute(
                    stmt.order_by(HostelAllocationHistory.effective_at.desc())
                )
            ).scalars().all()
            return [_history_dict(r) for r in rows]
