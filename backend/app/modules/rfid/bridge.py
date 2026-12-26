"""Reader scan bridge — latest-scan handoff from a reader to the assignment UI.

Readers (or a small companion client on the provisioning PC) POST a UID with
device credentials; the admin assignment station reads the latest scan. Redis
is used when available, with a process-local fallback so the flow also works
in local dev and tests where Redis is disabled.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from app.core.time import now

_TTL_SECONDS = 30
_local_scans: dict[str, dict[str, Any]] = {}


def _key(institution_id: str, device_uid: str) -> str:
    return f"t:{institution_id}:rfid:scan:{device_uid}"


async def publish_scan(institution_id: str, device_uid: str, uid: str) -> dict[str, Any]:
    payload = {"uid": uid, "device_uid": device_uid, "scanned_at": now().isoformat()}
    try:
        from app.core.redis import get_redis

        client = await get_redis()
        if client is not None:
            await client.set(_key(institution_id, device_uid), json.dumps(payload), ex=_TTL_SECONDS)
            return payload
    except Exception:
        pass
    _local_scans[_key(institution_id, device_uid)] = payload
    return payload


async def latest_scan(institution_id: str, device_uid: str) -> dict[str, Any] | None:
    key = _key(institution_id, device_uid)
    try:
        from app.core.redis import get_redis

        client = await get_redis()
        if client is not None:
            raw = await client.get(key)
            if raw:
                return json.loads(raw)
            return None
    except Exception:
        pass
    return _local_scans.get(key)
