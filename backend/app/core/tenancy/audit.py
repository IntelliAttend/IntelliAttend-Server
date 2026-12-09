"""Write a tenant-scoped audit event.

Never includes credentials: passwords are shown once at provisioning time and
must not appear in any ledger.
"""

from __future__ import annotations

import uuid
from typing import Any

from app.models.tenant_audit import TenantAuditEvent


async def record_tenant_audit(
    session: Any, *, institution_id: str, actor_id: str,
    action: str, target_id: str | None = None, detail: dict[str, Any] | None = None,
) -> TenantAuditEvent:
    row = TenantAuditEvent(
        id=f"ta_{uuid.uuid4().hex[:20]}",
        institution_id=institution_id,
        actor_id=actor_id,
        action=action,
        target_id=target_id,
        detail=detail or {},
    )
    session.add(row)
    await session.flush()
    return row
