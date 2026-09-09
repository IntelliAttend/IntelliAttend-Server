"""
RealtimeService — Thin wrapper over websocket_manager with event routing.

Owns:
  - WebSocket connection lifecycle
  - Room membership
  - Event broadcasting (single instance + Redis PubSub backplane)
  - State sync on connect
"""

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import WebSocket

logger = logging.getLogger(__name__)


@dataclass
class ConnectionHandle:
    """Tracks a WebSocket connection."""

    websocket: WebSocket
    role: str
    user_id: str
    rooms: list[str]


@dataclass
class BroadcastResult:
    """Result of a broadcast operation."""

    room_id: str
    subscriber_count: int
    method: str


class RealtimeGateway:
    """Thin wrapper over ConnectionManager with event routing."""

    def __init__(self):
        self._cm = None

    @property
    def manager(self):
        """Lazy import to avoid circular dependencies."""
        if self._cm is None:
            from app.services.system.websocket_manager import manager

            self._cm = manager
        return self._cm

    async def connect(self, websocket: WebSocket, role: str = "unknown") -> None:
        """Accept WebSocket, track in active_sockets."""
        await self.manager.connect(websocket, room_type=role)

    def join_room(self, websocket: WebSocket, room_id: str) -> None:
        """Subscribe connection to a room."""
        self.manager.join_room(websocket, room_id)

    def leave_room(self, websocket: WebSocket, room_id: str) -> None:
        """Unsubscribe connection from a room."""
        self.manager.leave_room(websocket, room_id)

    def disconnect(self, websocket: WebSocket, role: str = "unknown") -> None:
        """Remove socket from all rooms, clean up tracking."""
        self.manager.disconnect(websocket, room_type=role)

    async def broadcast(self, room_id: str, event: str, payload: dict) -> BroadcastResult:
        """Publish event to room via Redis backplane + local delivery."""
        message = {"type": event, "event": event}
        message.update(payload)

        await self.manager.broadcast_to_room(room_id, message)
        return BroadcastResult(
            room_id=room_id,
            subscriber_count=self.manager.get_board_subscriber_count(room_id.split(":")[-1])
            if "board:" in room_id
            else 0,
            method="redis_backplane",
        )

    async def broadcast_to_section(
        self, section_id: str, event: str, payload: dict
    ) -> BroadcastResult:
        """Broadcast to a section room (students)."""
        message = {"type": event, "event": event}
        message.update(payload)
        await self.manager.broadcast_to_section(section_id, message)
        return BroadcastResult(
            room_id=f"section:{section_id}", subscriber_count=0, method="redis_backplane"
        )

    async def broadcast_to_attendance(
        self, session_id: str, event: str, payload: dict
    ) -> BroadcastResult:
        """Broadcast to an attendance room (faculty + SmartBoard)."""
        message = {"type": event, "event": event}
        message.update(payload)
        await self.manager.broadcast_to_attendance(session_id, message)
        return BroadcastResult(
            room_id=f"attendance:{session_id}", subscriber_count=0, method="redis_backplane"
        )

    async def send_personal(self, user_id: str, event: str, payload: dict) -> BroadcastResult:
        """Send to user:{user_id} room."""
        message = {"type": event, "event": event}
        message.update(payload)
        await self.manager.broadcast_to_user(user_id, message)
        return BroadcastResult(
            room_id=f"user:{user_id}", subscriber_count=0, method="redis_backplane"
        )

    async def send_to_board(self, board_id: str, event: str, payload: dict) -> BroadcastResult:
        """Send to board:{board_id} room."""
        message = {"type": event, "event": event}
        message.update(payload)
        result = await self.manager.broadcast_to_board(board_id, message)
        return BroadcastResult(
            room_id=f"board:{board_id}",
            subscriber_count=result.get("subscriber_count", 0),
            method=result.get("method", "unknown"),
        )

    async def send_to_faculty(self, faculty_id: str, event: str, payload: dict) -> BroadcastResult:
        """Send to faculty:{faculty_id} room."""
        message = {"type": event, "event": event}
        message.update(payload)
        await self.manager.broadcast_to_faculty(faculty_id, message)
        return BroadcastResult(
            room_id=f"faculty:{faculty_id}", subscriber_count=0, method="redis_backplane"
        )

    async def start_backplane(self) -> None:
        """Start Redis PubSub listener for cross-instance sync."""
        await self.manager.start_backplane_listener()

    async def stop_backplane(self) -> None:
        """Stop Redis PubSub listener."""
        await self.manager.stop_backplane_listener()

    async def heartbeat_loop(self) -> None:
        """Prune dead connections every 30s. Runs as background task."""
        await self.manager.heartbeat()

    def socket_count(self) -> int:
        return self.manager.socket_count()  # type: ignore[no-any-return]

    def room_count(self) -> int:
        return self.manager.room_count()  # type: ignore[no-any-return]


# Module-level singleton
realtime_gateway = RealtimeGateway()
