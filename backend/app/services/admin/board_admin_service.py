"""
BoardAdminService — Admin operations for SmartBoard user management.
Manages board user records in PostgreSQL (User + BoardProfile).
Firebase Auth user creation is handled separately (frontend or script).
"""

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select

from app.core.database import get_session_factory
from app.models.board_profile import BoardProfile
from app.models.department import Room
from app.models.institution import Institution
from app.models.user import User
from app.services.board.board_hydration_service import BoardHydrationService

logger = logging.getLogger(__name__)


class BoardAdminService:

    @staticmethod
    async def create_board(
        board_id: str,
        name: str,
        email: str,
        room_id: str | None = None,
        firebase_uid: str | None = None,
        device_name: str | None = None,
        institution_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a board user in PostgreSQL with its BoardProfile."""
        factory = get_session_factory()
        async with factory() as session:
            existing = await session.get(User, board_id)
            if existing:
                raise ValueError(f"Board user {board_id} already exists")

            user = User(
                id=board_id,
                email=email,
                name=name,
                role="board",
                firebase_uid=firebase_uid,
                auth_status="active",
                institution_id=institution_id,
                is_active=True,
            )
            session.add(user)
            await session.flush()

            bp = BoardProfile(
                user_id=board_id,
                room_id=room_id,
                device_name=device_name or f"SmartBoard-{board_id}",
                status="active",
            )
            session.add(bp)
            await session.commit()

        if room_id:
            try:
                await BoardHydrationService.get_hydration_data(
                    board_user_id=board_id,
                    room_id=room_id,
                )
            except Exception:
                logger.warning(
                    "Failed to warm hydration cache for board %s",
                    board_id,
                )

        return {
            "board_id": board_id,
            "name": name,
            "email": email,
            "room_id": room_id,
            "status": "active",
        }

    @staticmethod
    def _format_board_response(
        user: Any,
        bp: Any | None,
        room: Any | None,
        institution: Any | None,
        detail: bool = False,
    ) -> dict[str, Any]:
        base = {
            "board_id": user.id,
            "name": user.name,
            "email": user.email,
            "room_id": bp.room_id if bp else None,
            "room_number": room.room_number if room else None,
            "building": room.building if room else None,
            "floor": room.floor if room else None,
            "device_name": bp.device_name if bp else None,
            "status": bp.status if bp else "unknown",
            "auth_status": user.auth_status,
            "is_active": user.is_active,
            "institution_name": institution.name if institution else None,
            "last_heartbeat_at": bp.last_heartbeat_at.isoformat() if bp and bp.last_heartbeat_at else None,
            "last_telemetry_at": bp.last_telemetry_at.isoformat() if bp and bp.last_telemetry_at else None,
            "app_version": bp.app_version if bp else None,
            "screen_state": bp.screen_state if bp else None,
            "created_at": user.created_at.isoformat() if user.created_at else None,
        }
        if bp:
            hw = bp.hardware_details if isinstance(bp.hardware_details, dict) else {}
            base.update({
                "hardware_fingerprint": bp.hardware_fingerprint,
                "os_name": bp.os_name or hw.get("os_name"),
                "os_version": bp.os_version or hw.get("os_version"),
                "firmware_version": bp.firmware_version or hw.get("firmware_version"),
                "brand": bp.brand or hw.get("brand"),
                "model": bp.model or hw.get("model"),
                "motherboard_serial": bp.motherboard_serial or hw.get("motherboard_serial"),
                "disk_serial": bp.disk_serial or hw.get("disk_serial"),
                "cpu_id": bp.cpu_id or hw.get("cpu_id"),
                "cpu_model": bp.cpu_model or hw.get("cpu_model"),
                "cpu_cores": bp.cpu_cores or hw.get("cpu_cores"),
                "cpu_arch": bp.cpu_arch or hw.get("cpu_arch"),
                "ram_gb": bp.ram_gb or hw.get("ram_gb"),
                "ram_total_gb": bp.ram_total_gb or hw.get("ram_total_gb"),
                "storage_type": bp.storage_type or hw.get("storage_type"),
                "storage_total_gb": bp.storage_total_gb or hw.get("storage_total_gb"),
                "mac_address": bp.mac_address or hw.get("mac_address"),
                "network_wifi_mac": bp.network_wifi_mac or hw.get("network_wifi_mac"),
                "network_ip": bp.network_ip or hw.get("network_ip"),
                "screen_resolution": bp.screen_resolution or hw.get("screen_resolution"),
                "screen_size_inch": bp.screen_size_inch or hw.get("screen_size_inch"),
                "touch_capable": bp.touch_capable if bp.touch_capable is not None else hw.get("touch_capable"),
                "cpu_load_percent": bp.cpu_load_percent,
                "memory_usage_mb": bp.memory_usage_mb,
                "storage_free_gb": bp.storage_free_gb,
                "ram_free_gb": bp.ram_free_gb,
                "network_latency_ms": bp.network_latency_ms,
            })
        if detail:
            base.update({
                "floor": room.floor if room else None,
                "firebase_uid": user.firebase_uid,
                "institution_id": user.institution_id,
                "updated_at": bp.updated_at.isoformat() if bp and bp.updated_at else None,
            })
        return base

    @staticmethod
    async def list_boards() -> list[dict[str, Any]]:
        """List all board users with their profiles."""
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                select(User, BoardProfile, Room, Institution)
                .outerjoin(BoardProfile, User.id == BoardProfile.user_id)
                .outerjoin(Room, BoardProfile.room_id == Room.id)
                .outerjoin(Institution, User.institution_id == Institution.id)
                .where(User.role == "board", User.deleted_at.is_(None))
                .order_by(User.name)
            )
            result = await session.execute(stmt)
            rows = result.all()

            boards = []
            for user, bp, room, institution in rows:
                boards.append(BoardAdminService._format_board_response(user, bp, room, institution))
            return boards

    @staticmethod
    async def get_board(board_id: str) -> dict[str, Any] | None:
        """Get a single board's details."""
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                select(User, BoardProfile, Room, Institution)
                .outerjoin(BoardProfile, User.id == BoardProfile.user_id)
                .outerjoin(Room, BoardProfile.room_id == Room.id)
                .outerjoin(Institution, User.institution_id == Institution.id)
                .where(User.id == board_id, User.role == "board")
            )
            result = await session.execute(stmt)
            row = result.one_or_none()

            if not row:
                return None

            user, bp, room, institution = row
            return BoardAdminService._format_board_response(user, bp, room, institution, detail=True)

    @staticmethod
    async def update_board(
        board_id: str,
        name: str | None = None,
        email: str | None = None,
        room_id: str | None = None,
        device_name: str | None = None,
        is_active: bool | None = None,
    ) -> dict[str, Any] | None:
        """Update a board user's User and/or BoardProfile."""
        factory = get_session_factory()
        async with factory() as session:
            user = await session.get(User, board_id)
            if not user or user.role != "board":
                return None

            if name is not None:
                user.name = name
            if email is not None:
                user.email = email
            if is_active is not None:
                user.is_active = is_active

            stmt = select(BoardProfile).where(BoardProfile.user_id == board_id)
            result = await session.execute(stmt)
            bp = result.scalar_one_or_none()

            if bp:
                if room_id is not None:
                    bp.room_id = room_id
                if device_name is not None:
                    bp.device_name = device_name
                bp.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)

            await session.commit()

        if room_id:
            try:
                await BoardHydrationService.get_hydration_data(
                    board_user_id=board_id,
                    room_id=room_id,
                )
            except Exception:
                logger.warning(
                    "Failed to warm hydration cache for board %s",
                    board_id,
                )

        return await BoardAdminService.get_board(board_id)

    @staticmethod
    async def delete_board(board_id: str) -> bool:
        """Soft-delete a board user."""
        factory = get_session_factory()
        async with factory() as session:
            user = await session.get(User, board_id)
            if not user or user.role != "board":
                return False

            user.deleted_at = datetime.now(timezone.utc).replace(tzinfo=None)
            user.is_active = False

            stmt = select(BoardProfile).where(BoardProfile.user_id == board_id)
            result = await session.execute(stmt)
            bp = result.scalar_one_or_none()
            if bp:
                bp.status = "deactivated"
                bp.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)

            await session.commit()

        await BoardHydrationService.invalidate(board_id)
        return True

    @staticmethod
    async def assign_room(board_id: str, room_id: str) -> dict[str, Any] | None:
        """Assign or reassign a board to a room."""
        factory = get_session_factory()
        async with factory() as session:
            user = await session.get(User, board_id)
            if not user or user.role != "board":
                return None

            room = await session.get(Room, room_id)
            if not room:
                raise ValueError(f"Room {room_id} not found")

            stmt = select(BoardProfile).where(BoardProfile.user_id == board_id)
            result = await session.execute(stmt)
            bp = result.scalar_one_or_none()

            if not bp:
                bp = BoardProfile(
                    user_id=board_id,
                    room_id=room_id,
                    device_name=f"SmartBoard-{board_id}",
                    status="active",
                )
                session.add(bp)
            else:
                bp.room_id = room_id
                bp.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)

            await session.commit()

        try:
            await BoardHydrationService.get_hydration_data(
                board_user_id=board_id,
                room_id=room_id,
            )
        except Exception:
            logger.warning(
                "Failed to warm hydration cache for board %s after room assignment",
                board_id,
            )

        return await BoardAdminService.get_board(board_id)
