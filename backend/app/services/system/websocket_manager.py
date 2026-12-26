"""
WebSocket Manager — Real-Time Event Bus with Redis Pub/Sub Backplane

Room naming convention (4 types):
  section:{section_code}     — students receive lifecycle events
  attendance:{session_id}    — faculty (RW) + SmartBoard (RO) receive live attendance
  user:{student_id}          — one student receives private notifications
  faculty:{faculty_id}       — one faculty receives private notifications
  admin_heatmap              — tenant-scoped channel for admin dashboards

Cross-instance broadcasts use a Redis Pub/Sub backplane so all Cloud Run
replicas stay in sync without central coordination.

Fallback: if Redis is unavailable, broadcast falls back to a direct local-only
broadcast so a Redis blip never breaks real-time telemetry.
"""

import asyncio
import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any, Dict, Set

from fastapi import WebSocket

from app.core.observability.metrics import (
    record_ws_connect,
    record_ws_disconnect,
    record_ws_error,
    record_ws_message,
    set_active_websockets,
)

logger = logging.getLogger(__name__)

WS_INSTANCE_ID = uuid.uuid4().hex[:8]
ROOM_PUBSUB_PREFIX = "ws:room:"
GLOBAL_PUBSUB_PREFIX = "ws:global:"

ROOM_PREFIX_SECTION = "section:"
ROOM_PREFIX_ATTENDANCE = "attendance:"
ROOM_PREFIX_USER = "user:"
ROOM_PREFIX_FACULTY = "faculty:"
ROOM_PREFIX_BOARD = "board:"


def _room_type(room_id: str) -> str:
    if room_id.startswith("board:"):
        return "board"
    if room_id.startswith("attendance:"):
        return "attendance"
    if room_id.startswith("section:"):
        return "section"
    if room_id.startswith("faculty:"):
        return "faculty"
    if room_id.startswith("user:"):
        return "user"
    return "unknown"


def _room_key(room_id: str) -> str:
    """The room a socket actually sits in, and the channel a broadcast uses.

    A section code ("CSE-3A") is only unique inside a campus, so a room
    named after a section would put two campuses' students in the same
    room - and a timetable or session broadcast to one would reach the
    other. Section rooms and admin heat-map channels are therefore qualified
    by the tenant.

    Every other room is named after an id that is unique across campuses
    (a board id, a session id, a user id), so those are left alone.
    """
    if "|" in room_id:
        return room_id
    if not (room_id.startswith(ROOM_PREFIX_SECTION) or room_id.startswith("admin_heatmap")):
        return room_id

    from app.core.tenancy.context import get_tenant_context

    ctx = get_tenant_context()
    tenant_id = ctx.tenant_id if ctx and ctx.tenant_id else ""
    if not tenant_id:
        # No campus on the stack. Broadcasting into the shared bucket would
        # reach another campus's sockets, so the message goes nowhere
        # instead - and says so.
        logger.warning(
            "WS room %s has no campus on the stack; the broadcast will not be delivered",
            room_id,
        )
        return f"{room_id}|no-tenant"
    return f"{room_id}|{tenant_id}"


class ConnectionManager:
    """
    Manages WebSocket connections with 5 room types + global channel.
    """

    def __init__(self):
        self.rooms: dict[str, set[WebSocket]] = {}
        self.global_channels: dict[str, set[WebSocket]] = {}
        self.active_sockets: set[WebSocket] = set()
        self._backplane_task: asyncio.Task | None = None
        self._heartbeat_task: asyncio.Task | None = None

    async def connect(self, websocket: WebSocket, room_type: str = "unknown"):
        """Accept a WebSocket connection and track it."""
        await websocket.accept()
        self.active_sockets.add(websocket)
        set_active_websockets(len(self.active_sockets), len(self.rooms))
        record_ws_connect(room_type)
        logger.info("WS CONNECT")

    def join_room(self, websocket: WebSocket, room_id: str):
        """Subscribe a socket to a room."""
        key = _room_key(room_id)
        if key not in self.rooms:
            self.rooms[key] = set()
        self.rooms[key].add(websocket)
        logger.info("WS JOINED ROOM: %s", key)

    def leave_room(self, websocket: WebSocket, room_id: str):
        """Unsubscribe a socket from a room."""
        key = _room_key(room_id)
        if key in self.rooms and websocket in self.rooms[key]:
            self.rooms[key].remove(websocket)
            if not self.rooms[key]:
                del self.rooms[key]
            logger.debug("Socket left room: %s", key)

    def join_global(self, websocket: WebSocket, channel: str):
        """Subscribe a socket to a tenant-qualified global channel."""
        key = _room_key(channel)
        self.global_channels.setdefault(key, set()).add(websocket)
        logger.debug("Socket joined global channel: %s", key)

    def disconnect(self, websocket: WebSocket, room_type: str = "unknown"):
        """Remove socket from all rooms, channels, and tracking."""
        if websocket in self.active_sockets:
            self.active_sockets.remove(websocket)
            set_active_websockets(len(self.active_sockets), len(self.rooms))
        record_ws_disconnect(room_type)
        logger.info("WS DISCONNECT")

        for room_id, sockets in list(self.rooms.items()):
            if websocket in sockets:
                sockets.remove(websocket)
                if not sockets:
                    del self.rooms[room_id]

        for channel, sockets in self.global_channels.items():
            if websocket in sockets:
                sockets.remove(websocket)

    async def broadcast_to_room(self, room_id: str, message: Any):
        """
        Publish a message to a room via Redis backplane AND local broadcast.

        Always delivers locally to avoid depending on the Redis backplane listener
        (which only runs in the main server process).
        """
        payload = message if isinstance(message, str) else json.dumps(message)
        key = _room_key(room_id)

        try:
            from app.core.redis import redis_client

            if redis_client:
                envelope = json.dumps({"_origin": WS_INSTANCE_ID, "data": payload})
                await redis_client.publish(
                    f"{ROOM_PUBSUB_PREFIX}{key}",
                    envelope,
                )
        except Exception:
            logger.debug("Redis backplane unavailable, falling back to local broadcast")

        await self._local_broadcast_to_room(key, payload)

    async def broadcast_to_global(self, channel: str, message: Any):
        """Publish to a tenant-scoped global channel via Redis backplane AND local broadcast."""
        payload = message if isinstance(message, str) else json.dumps(message)
        key = _room_key(channel)

        try:
            from app.core.redis import redis_client

            if redis_client:
                envelope = json.dumps({"_origin": WS_INSTANCE_ID, "data": payload})
                await redis_client.publish(
                    f"{GLOBAL_PUBSUB_PREFIX}{key}",
                    envelope,
                )
        except Exception:
            logger.debug("Redis backplane unavailable, falling back to local broadcast")

        await self._local_broadcast_to_global(key, payload)

    async def broadcast_to_section(self, section_id: str, message: Any):
        """Broadcast to a section room (students)."""
        await self.broadcast_to_room(f"{ROOM_PREFIX_SECTION}{section_id}", message)

    async def broadcast_to_attendance(self, session_id: str, message: Any):
        """Broadcast to an attendance room (faculty + SmartBoard)."""
        await self.broadcast_to_room(f"{ROOM_PREFIX_ATTENDANCE}{session_id}", message)

    async def broadcast_to_user(self, student_id: str, message: Any):
        """Broadcast to a user room (private student notification)."""
        await self.broadcast_to_room(f"{ROOM_PREFIX_USER}{student_id}", message)

    async def broadcast_to_faculty(self, faculty_id: str, message: Any):
        """Broadcast to a faculty room (private faculty notification)."""
        await self.broadcast_to_room(f"{ROOM_PREFIX_FACULTY}{faculty_id}", message)

    def get_board_subscriber_count(self, board_id: str) -> int:
        """Return the number of local WebSocket subscribers in a board room."""
        room_id = f"{ROOM_PREFIX_BOARD}{board_id}"
        if room_id not in self.rooms:
            return 0
        return len(self.rooms[room_id])

    async def broadcast_to_board(self, board_id: str, message: Any) -> dict:
        """Broadcast to a SmartBoard room (private board notification).

        Always publishes to the Redis backplane so other Cloud Run instances
        can deliver the message to boards connected there.  Locally delivers
        to any subscribers on this instance as well.

        Injects a monotonic ``event_seq`` (per board) into every payload so
        clients can detect gaps after a reconnect and trigger re-hydration.

        Returns delivery status dict:
          - subscriber_count: local WS connections the message was sent to
          - method: 'redis_backplane' | 'local' | 'no_subscribers'
        """
        room_id = f"{ROOM_PREFIX_BOARD}{board_id}"
        subscriber_count = self.get_board_subscriber_count(board_id)

        # Increment per-board sequence number and inject into payload.
        event_seq = 0
        try:
            from app.core.redis import redis_client

            if redis_client:
                event_seq = int(await redis_client.incr(f"ws:seq:{board_id}"))
        except Exception:
            logger.debug("Redis seq increment failed for board %s", board_id)

        # Inject event_seq into the message before serialization.
        if isinstance(message, dict):
            message = {**message, "event_seq": event_seq}

        payload = message if isinstance(message, str) else json.dumps(message)
        key = _room_key(room_id)

        # Always publish to Redis backplane so other instances can deliver
        try:
            from app.core.redis import redis_client

            if redis_client:
                envelope = json.dumps({"_origin": WS_INSTANCE_ID, "data": payload})
                await redis_client.publish(f"{ROOM_PUBSUB_PREFIX}{key}", envelope)
        except Exception:
            logger.debug("Redis backplane unavailable, falling back to local broadcast")

        # Also deliver locally if we have subscribers on this instance
        if subscriber_count > 0:
            await self._local_broadcast_to_room(key, payload)

        method = "redis_backplane" if subscriber_count > 0 else "no_subscribers"
        return {"subscriber_count": subscriber_count, "method": method}

    async def _local_broadcast_to_room(self, room_id: str, payload: str) -> None:
        """Send payload to all local WebSocket connections in a room."""
        if room_id not in self.rooms:
            return

        rtype = _room_type(room_id)
        dead_sockets = set()
        for socket in list(self.rooms[room_id]):
            try:
                await socket.send_text(payload)
                record_ws_message(rtype)
            except Exception:
                dead_sockets.add(socket)
                record_ws_error(rtype)

        for socket in dead_sockets:
            self.disconnect(socket)

    async def _local_broadcast_to_global(self, channel: str, payload: str) -> None:
        """Send payload to all local WebSocket connections on a tenant channel."""
        sockets = self.global_channels.get(_room_key(channel))
        if not sockets:
            return

        dead_sockets = set()
        for socket in list(sockets):
            try:
                await socket.send_text(payload)
                record_ws_message("global")
            except Exception:
                dead_sockets.add(socket)
                record_ws_error("global")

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
        """Send heartbeat to all active sockets every 30s, prune dead ones."""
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
                logger.info("Pruning %d dead WebSocket connections", len(dead_sockets))
                for socket in dead_sockets:
                    self.disconnect(socket)

    def socket_count(self) -> int:
        return len(self.active_sockets)

    def room_count(self) -> int:
        return len(self.rooms)

    async def broadcast(self, message: Any, channel: str = "admin_heatmap"):
        """Generic broadcast (used by gatepass module)."""
        await self.broadcast_to_global(channel, message)


async def _redis_backplane_listener(manager: ConnectionManager) -> None:
    """Background daemon: subscribe to ws:room:* and ws:global:* and re-broadcast locally."""
    import redis.asyncio as aioredis

    from app.core.config import settings

    backoff = 1
    while True:
        pubsub = None
        conn = None
        try:
            conn = aioredis.from_url(
                settings.REDIS_URL,
                encoding="utf-8",
                decode_responses=True,
                socket_keepalive=True,
                socket_timeout=None,
                health_check_interval=30,
                max_connections=5,
            )
            await conn.ping()
            pubsub = conn.pubsub()
            await pubsub.psubscribe(f"{ROOM_PUBSUB_PREFIX}*")
            await pubsub.psubscribe(f"{GLOBAL_PUBSUB_PREFIX}*")
            logger.info(
                "Redis backplane listener: subscribed to %s* and %s* (%s)",
                ROOM_PUBSUB_PREFIX,
                GLOBAL_PUBSUB_PREFIX,
                WS_INSTANCE_ID,
            )
            backoff = 1
            async for message in pubsub.listen():
                if message.get("type") != "pmessage":
                    continue
                channel: str = message.get("channel", "")
                raw: str = message.get("data", "")

                if isinstance(raw, bytes):
                    raw = raw.decode()

                # Unwrap origin envelope — skip messages we published ourselves.
                try:
                    envelope = json.loads(raw)
                    if isinstance(envelope, dict) and "_origin" in envelope:
                        if envelope["_origin"] == WS_INSTANCE_ID:
                            continue
                        payload = envelope["data"]
                    else:
                        payload = raw
                except (json.JSONDecodeError, KeyError):
                    payload = raw

                if isinstance(payload, bytes):
                    payload = payload.decode()

                if channel.startswith(ROOM_PUBSUB_PREFIX):
                    room_id = channel[len(ROOM_PUBSUB_PREFIX) :]
                    await manager._local_broadcast_to_room(room_id, payload)
                elif channel.startswith(GLOBAL_PUBSUB_PREFIX):
                    global_ch = channel[len(GLOBAL_PUBSUB_PREFIX) :]
                    await manager._local_broadcast_to_global(global_ch, payload)
        except asyncio.CancelledError:
            logger.debug("Redis backplane listener: cancelled (%s)", WS_INSTANCE_ID)
            if pubsub:
                await pubsub.close()
            if conn:
                await conn.aclose()
            return
        except Exception as e:
            logger.warning(
                "Redis backplane listener: (%s) reconnecting in %ds: %s",
                WS_INSTANCE_ID,
                backoff,
                e,
            )
            if pubsub:
                try:
                    await pubsub.close()
                except Exception as e:
                    logger.warning("Failed to close pubsub: %s", e)
            if conn:
                try:
                    await conn.aclose()
                except Exception as e:
                    logger.warning("Failed to close Redis connection: %s", e)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60)


manager = ConnectionManager()
