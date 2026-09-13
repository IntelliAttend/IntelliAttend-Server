"""
WebSocket Manager - Advanced Real-Time Telemetry & Pub/Sub
"""

import asyncio
import json
import logging
from datetime import UTC, datetime
from typing import Any, Dict, Set

from fastapi import WebSocket

logger = logging.getLogger(__name__)


class ConnectionManager:
    """
    Manages WebSocket connections with Room-based isolation and Global broadcasting.
    Supports PRD requirements for high-concurrency telemetry.
    """

    def __init__(self):
        # session_id -> set of WebSockets (The Rooms)
        self.rooms: dict[str, set[WebSocket]] = {}

        # global_channel -> set of WebSockets (For Deans/Admins)
        self.global_channels: dict[str, set[WebSocket]] = {"admin_heatmap": set()}

        # Track all active sockets for health monitoring
        self.active_sockets: set[WebSocket] = set()

    async def connect(
        self, websocket: WebSocket, room_id: str | None = None, global_channel: str | None = None
    ):
        """
        Connect and subscribe a client to a specific room or global channel.
        """
        await websocket.accept()
        self.active_sockets.add(websocket)

        if room_id:
            if room_id not in self.rooms:
                self.rooms[room_id] = set()
            self.rooms[room_id].add(websocket)
            logger.info(f"Client joined room: {room_id}")

        if global_channel:
            if global_channel in self.global_channels:
                self.global_channels[global_channel].add(websocket)
                logger.info(f"Client joined global channel: {global_channel}")

    def disconnect(self, websocket: WebSocket):
        """
        Gracefully remove socket from all subscriptions.
        """
        if websocket in self.active_sockets:
            self.active_sockets.remove(websocket)

        # Remove from all rooms
        for room_id, sockets in list(self.rooms.items()):
            if websocket in sockets:
                sockets.remove(websocket)
                if not sockets:
                    del self.rooms[room_id]

        # Remove from global channels
        for channel, sockets in self.global_channels.items():
            if websocket in sockets:
                sockets.remove(websocket)

    async def broadcast_to_room(self, room_id: str, message: Any):
        """
        Instant broadcast to a specific session room.
        Used for StudentJoined events (Faculty Telemetry).
        """
        if room_id not in self.rooms:
            return

        payload = message if isinstance(message, str) else json.dumps(message)
        dead_sockets = set()

        for socket in self.rooms[room_id]:
            try:
                await socket.send_text(payload)
            except Exception:
                dead_sockets.add(socket)

        for socket in dead_sockets:
            self.disconnect(socket)

    async def broadcast_to_global(self, channel: str, message: Any):
        """
        Broadcast to all subscribers of a global metric channel (Throttled).
        """
        if channel not in self.global_channels:
            return

        payload = message if isinstance(message, str) else json.dumps(message)
        dead_sockets = set()

        for socket in self.global_channels[channel]:
            try:
                await socket.send_text(payload)
            except Exception:
                dead_sockets.add(socket)

        for socket in dead_sockets:
            self.disconnect(socket)

    async def heartbeat(self):
        """
        PRD 5.1: Detect ghost connections via Ping/Pong.
        Runs as a background task.
        """
        while True:
            await asyncio.sleep(30)
            dead_sockets = set()

            for socket in list(self.active_sockets):
                try:
                    # Simple ping
                    await socket.send_json(
                        {"type": "heartbeat", "ts": datetime.now(UTC).isoformat()}
                    )
                except Exception:
                    dead_sockets.add(socket)

            if dead_sockets:
                logger.info(f"Pruning {len(dead_sockets)} dead WebSocket connections")
                for socket in dead_sockets:
                    self.disconnect(socket)


# Global connection manager instance
manager = ConnectionManager()


# Global connection manager instance
manager = ConnectionManager()
