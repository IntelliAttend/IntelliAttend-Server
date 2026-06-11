import asyncio
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from typing import Optional


@dataclass
class OtpEvent:
    user_id: str
    email: str
    otp: str
    purpose: str
    timestamp: float = field(default_factory=time.time)


_events: deque[OtpEvent] = deque(maxlen=200)
_waiter_queues: list[asyncio.Queue] = []


def push(user_id: str, email: str, otp: str, purpose: str) -> None:
    event = OtpEvent(user_id=user_id, email=email, otp=otp, purpose=purpose)
    _events.append(event)
    _notify_waiters(event)


def recent(limit: int = 50) -> list[dict]:
    return [asdict(e) for e in list(_events)[-limit:]]


def subscribe() -> asyncio.Queue:
    q: asyncio.Queue = asyncio.Queue(maxsize=100)
    _waiter_queues.append(q)
    return q


def unsubscribe(q: asyncio.Queue) -> None:
    try:
        _waiter_queues.remove(q)
    except ValueError:
        pass


def _notify_waiters(event: OtpEvent) -> None:
    dead = []
    for q in _waiter_queues:
        try:
            q.put_nowait(asdict(event))
        except asyncio.QueueFull:
            dead.append(q)
    for q in dead:
        unsubscribe(q)
