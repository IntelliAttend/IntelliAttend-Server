"""
WebSocket Manager - Advanced Real-Time Telemetry & Pub/Sub

Includes a Redis Pub/Sub backplane for cross-instance broadcast in Cloud Run.
Every Cloud Run instance runs a background listener subscribed to ws:room:*
via PSUBSCRIBE. When any instance calls broadcast_to_room(), it publishes
the message to Redis; every instance's listener receives it and forwards to
any local sockets in that room. This eliminates the "WebSocket Island" problem
where Instance A broadcasts to an empty room while Instance B holds the actual
connection.

Fallback: if Redis is unavailable, broadcast_to_room() falls back to a direct
local-only broadcast so a Redis blip never breaks real-time telemetry.
"""

import asyncio
import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any, Dict, Set

from fastapi import WebSocket

logger = logging.getLogger(__name__)

WS_INSTANCE_ID = uuid.uuid4().hex[:8]
ROOM_PUBSUB_PREFIX = "ws:room:"
GLOBAL_PUBSUB_PREFIX = "ws:global:"


class ConnectionManager:
    """
    Manages WebSocket connections with Room-based isolation and Global broadcasting.
    Supports PRD requirements for high-concurrency telemetry.

    Cross-instance broadcasts use a Redis Pub/Sub backplane so all Cloud Run
    replicas stay in sync without central coordination.
    """

    def __init__(self):
        # session_id -> set of WebSockets (The Rooms)
        self.rooms: Dict[str, Set[WebSocket]] = {}

        # global_channel -> set of WebSockets (For Deans/Admins)
        self.global_channels: Dict[str, Set[WebSocket]] = {"admin_heatmap": set()}

        # Track all active sockets for health monitoring
        self.active_sockets: Set[WebSocket] = set()

        # Background tasks
        self._backplane_task: asyncio.Task | None = None
        self._heartbeat_task: asyncio.Task | None = None

    async def connect(self, websocket: WebSocket, room_id: str = None, global_channel: str = None):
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
        Broadcast a message to all sockets in a room via the Redis backplane.

        Publishes the message to Redis on channel ws:room:{room_id}.
        Every Cloud Run instance's backplane listener receives it and forwards
        to its own local sockets. If Redis is unavailable, falls back to a
        direct local-only broadcast.
        """
        payload = message if isinstance(message, str) else json.dumps(message)

        try:
            from app.core.redis import redis_client

            if redis_client:
                await redis_client.publish(
                    f"{ROOM_PUBSUB_PREFIX}{room_id}",
                    payload,
                )
                return
        except Exception:
            logger.debug("Redis backplane unavailable, falling back to local broadcast")

        await self._local_broadcast_to_room(room_id, payload)

    async def broadcast_to_global(self, channel: str, message: Any):
        """
        Broadcast to all subscribers of a global metric channel (Throttled).

        Uses the Redis backplane when available, falls back to local-only.
        """
        payload = message if isinstance(message, str) else json.dumps(message)

        try:
            from app.core.redis import redis_client

            if redis_client:
                await redis_client.publish(
                    f"{GLOBAL_PUBSUB_PREFIX}{channel}",
                    payload,
                )
                return
        except Exception:
            logger.debug("Redis backplane unavailable, falling back to local broadcast")

        await self._local_broadcast_to_global(channel, payload)

    async def _local_broadcast_to_room(self, room_id: str, payload: str) -> None:
        """Send payload to all local WebSocket connections in a room."""
        if room_id not in self.rooms:
            return

        dead_sockets = set()
        for socket in self.rooms[room_id]:
            try:
                await socket.send_text(payload)
            except Exception:
                dead_sockets.add(socket)

        for socket in dead_sockets:
            self.disconnect(socket)

    async def _local_broadcast_to_global(self, channel: str, payload: str) -> None:
        """Send payload to all local WebSocket connections on a global channel."""
        if channel not in self.global_channels:
            return

        dead_sockets = set()
        for socket in self.global_channels[channel]:
            try:
                await socket.send_text(payload)
            except Exception:
                dead_sockets.add(socket)

        for socket in dead_sockets:
            self.disconnect(socket)

    async def start_backplane_listener(self) -> None:
        """Start the Redis Pub/Sub backplane listener as a background task."""
        if self._backplane_task is not None:
            return
        self._backplane_task = asyncio.create_task(_redis_backplane_listener(self))
        logger.debug("Redis backplane listener: started (%s)", WS_INSTANCE_ID)

    async def stop_backplane_listener(self) -> None:
        """Cancel the Redis backplane listener."""
        if self._backplane_task is None:
            return
        self._backplane_task.cancel()
        try:
            await self._backplane_task
        except asyncio.CancelledError:
            pass
        self._backplane_task = None
        logger.debug("Redis backplane listener: stopped")

    async def heartbeat(self):
        """
        PRD 5.1: Detect ghost connections via Ping/Pong.
        Runs as a background task.
        """
        self._heartbeat_task = asyncio.current_task()
        while True:
            await asyncio.sleep(30)
            dead_sockets = set()

            for socket in list(self.active_sockets):
                try:
                    await socket.send_json(
                        {"type": "heartbeat", "ts": datetime.now(UTC).isoformat()}
                    )
                except Exception:
                    dead_sockets.add(socket)

            if dead_sockets:
                logger.info(f"Pruning {len(dead_sockets)} dead WebSocket connections")
                for socket in dead_sockets:
                    self.disconnect(socket)


async def _redis_backplane_listener(manager: ConnectionManager) -> None:
    """Background daemon: subscribe to ws:room:* and ws:global:* and re-broadcast locally.

    Runs in every Cloud Run instance. Wrapped in a retry loop so a transient
    Redis connection drop does not silently kill the listener.
    """
    from app.core.redis import redis_client as r

    if not r:
        logger.warning("Redis backplane listener: Redis unavailable, skipping")
        return

    while True:
        try:
            pubsub = r.pubsub()
            await pubsub.psubscribe(f"{ROOM_PUBSUB_PREFIX}*")
            await pubsub.psubscribe(f"{GLOBAL_PUBSUB_PREFIX}*")
            logger.info(
                "Redis backplane listener: subscribed to %s* and %s* (%s)",
                ROOM_PUBSUB_PREFIX, GLOBAL_PUBSUB_PREFIX, WS_INSTANCE_ID,
            )
            async for message in pubsub.listen():
                if message.get("type") != "pmessage":
                    continue
                channel: str = message.get("channel", "")
                payload: str = message.get("data", "")

                if isinstance(payload, bytes):
                    payload = payload.decode()

                if channel.startswith(ROOM_PUBSUB_PREFIX):
                    room_id = channel[len(ROOM_PUBSUB_PREFIX):]
                    await manager._local_broadcast_to_room(room_id, payload)
                elif channel.startswith(GLOBAL_PUBSUB_PREFIX):
                    global_ch = channel[len(GLOBAL_PUBSUB_PREFIX):]
                    await manager._local_broadcast_to_global(global_ch, payload)
        except asyncio.CancelledError:
            logger.debug("Redis backplane listener: cancelled (%s)", WS_INSTANCE_ID)
            return
        except Exception as e:
            logger.warning(
                "Redis backplane listener: crashed (%s), restarting in 5s (%s)",
                e, WS_INSTANCE_ID,
            )
        await asyncio.sleep(5)


# Global connection manager instance
manager = ConnectionManager()
