"""Bind pre-uploaded artifacts to a domain record created by another service.

Used by apply flows whose creation logic lives outside ArtifactService. The
caller maps ArtifactServiceError to its own HTTP error convention.
"""

from __future__ import annotations

from typing import Any


async def bind_attachments(
    *,
    entity_type: str,
    entity_id: str,
    artifact_ids: list[str],
    actor_id: str,
) -> None:
    if not artifact_ids:
        return
    from app.core.database import get_session_factory
    from app.services.storage.artifact_service import ArtifactService

    factory = get_session_factory()
    async with factory() as session:
        await ArtifactService.bind(
            session,
            artifact_ids=list(artifact_ids),
            entity_type=entity_type,
            entity_id=str(entity_id),
            actor_id=actor_id,
        )
        await session.commit()
