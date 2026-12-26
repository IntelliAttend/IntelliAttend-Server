"""Idempotency-key enforcement for mutating endpoints.

The record is written in the caller's transaction: a rolled-back mutation
cannot poison the key, and a replay returns the stored response without
re-executing the mutation. Reusing a key with a different request hash is a
conflict, not a replay.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy.repository import guard_fetch_or_none
from app.models.idempotency import IdempotencyKey


class IdempotencyConflictError(Exception):
    code = "IDEMPOTENCY_CONFLICT"

    def __init__(self, key: str) -> None:
        self.key = key
        super().__init__(f"Idempotency key {key!r} was already used with a different payload")


def request_hash(body: Any) -> str:
    payload = body.model_dump(mode="json") if hasattr(body, "model_dump") else body
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def begin_idempotency(
    session: AsyncSession,
    *,
    institution_id: str,
    key: str,
    endpoint: str,
    body: Any,
) -> tuple[IdempotencyKey, dict[str, Any] | None]:
    """Return (record, replay_response) for this key.

    A pending record (status_code is None) means the mutation is in progress;
    the caller should execute it and then call `complete_idempotency`.
    """
    digest = request_hash(body)
    row = guard_fetch_or_none(
        await session.get(IdempotencyKey, (institution_id, key, endpoint))
    )
    if row is not None:
        if row.request_hash != digest:
            raise IdempotencyConflictError(key)
        if row.status_code is not None:
            return row, {"status_code": row.status_code, "body": row.response_body}
        return row, None

    row = IdempotencyKey(
        institution_id=institution_id,
        key=key,
        endpoint=endpoint,
        request_hash=digest,
        status_code=None,
        response_body=None,
    )
    session.add(row)
    await session.flush()
    return row, None


async def complete_idempotency(
    session: AsyncSession,
    row: IdempotencyKey,
    *,
    status_code: int,
    response_body: dict[str, Any],
) -> None:
    row.status_code = status_code
    row.response_body = response_body
    await session.flush()

