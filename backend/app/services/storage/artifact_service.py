"""ArtifactService — the single public entry point for stored files.

Every operation resolves the ledger row through tenant-scoped queries before
it touches the object store. A storage key is never accepted from a caller.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, text

from app.core.config import settings
from app.core.tenancy.artifact_policy import (
    ArtifactPolicyError,
    build_storage_path,
    policy_for,
    validate_entity_type,
    validate_upload,
)
from app.core.tenancy.audit import record_tenant_audit
from app.core.tenancy.context import get_tenant_context
from app.core.tenancy.repository import (
    belongs_to_current_tenant,
    scope_select,
    stamp_instance,
)
from app.models.artifact import Artifact, ArtifactUsage
from app.services.storage.object_store import get_object_store
from app.services.storage.r2_client import compute_sha256


class ArtifactServiceError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _tenant_id() -> str:
    ctx = get_tenant_context()
    if ctx is None or not ctx.tenant_id:
        raise ArtifactServiceError("TENANT_CONTEXT_MISSING", "No tenant context", 403)
    return ctx.tenant_id


def _require_module(module: str) -> None:
    ctx = get_tenant_context()
    if ctx is None or not ctx.tenant_id:
        raise ArtifactServiceError("TENANT_CONTEXT_MISSING", "No tenant context", 403)
    if ctx.modules and not any(getattr(m, "value", str(m)) == module for m in ctx.modules):
        raise ArtifactServiceError("MODULE_NOT_ENABLED", f"Module {module} is not enabled", 403)


async def _reserve(session: Any, *, institution_id: str, user_id: str, kind: str, size: int) -> None:
    """Atomically reserve quota. Caller commits with the ledger write."""
    if session.bind.dialect.name == "postgresql":
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
            {"key": f"{institution_id}:artifact:{kind}"},
        )
    row = (
        await session.execute(
            select(ArtifactUsage).where(
                ArtifactUsage.institution_id == institution_id,
                ArtifactUsage.user_id == user_id,
                ArtifactUsage.kind == kind,
            )
        )
    ).scalar_one_or_none()
    current_bytes = row.bytes if row is not None else 0
    current_count = row.count if row is not None else 0
    # Check before inserting so a rejected upload leaves no zero-count row.
    if (
        current_bytes + size > settings.ARTIFACT_TENANT_MAX_BYTES
        or size > settings.ARTIFACT_USER_MAX_BYTES
    ):
        raise ArtifactServiceError(
            "STORAGE_QUOTA_EXCEEDED",
            "Storage quota exceeded for this tenant or user",
            413,
        )
    if row is None:
        row = ArtifactUsage(
            institution_id=institution_id, user_id=user_id, kind=kind, bytes=0, count=0
        )
        session.add(row)
    row.bytes = current_bytes + size
    row.count = current_count + 1
    await session.flush()


async def _release(session: Any, *, institution_id: str, user_id: str, kind: str, size: int) -> None:
    row = (
        await session.execute(
            select(ArtifactUsage).where(
                ArtifactUsage.institution_id == institution_id,
                ArtifactUsage.user_id == user_id,
                ArtifactUsage.kind == kind,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return
    row.bytes = max(0, row.bytes - size)
    row.count = max(0, row.count - 1)
    await session.flush()


class ArtifactService:
    """Upload, resolve, authorize and retire artifacts."""

    @staticmethod
    async def upload(
        session: Any,
        *,
        data: bytes,
        file_name: str,
        mime_type: str,
        kind: str,
        entity_type: str,
        owner_id: str,
        actor_id: str | None = None,
        entity_id: str | None = None,
    ) -> Artifact:
        try:
            policy, ext = validate_upload(kind, file_name, mime_type, len(data))
            validate_entity_type(entity_type)
        except ArtifactPolicyError as exc:
            raise ArtifactServiceError(exc.code, exc.message) from exc

        _require_module(policy.module)
        institution_id = _tenant_id()

        from app.services.storage.clamav_client import scan_bytes

        is_clean, scan_result = await scan_bytes(data)
        if not is_clean:
            raise ArtifactServiceError("QUARANTINED", scan_result, 422)

        sha256 = compute_sha256(data)

        # Dedup only inside one owning entity. Never copy a private object to
        # another owner — that was the defect in the old resource pipeline.
        if entity_id:
            existing = (
                await session.execute(
                    select(Artifact).where(
                        Artifact.institution_id == institution_id,
                        Artifact.kind == kind,
                        Artifact.entity_id == entity_id,
                        Artifact.sha256 == sha256,
                        Artifact.is_active.is_(True),
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                return existing
            if policy.max_per_entity is not None:
                used = (
                    await session.execute(
                        select(func.count()).select_from(Artifact).where(
                            Artifact.institution_id == institution_id,
                            Artifact.kind == kind,
                            Artifact.entity_id == entity_id,
                            Artifact.is_active.is_(True),
                        )
                    )
                ).scalar_one()
                if used >= policy.max_per_entity:
                    raise ArtifactServiceError(
                        "ARTIFACT_LIMIT", "Too many attachments for this record", 413
                    )

        await _reserve(
            session,
            institution_id=institution_id,
            user_id=owner_id,
            kind=kind,
            size=len(data),
        )

        artifact_id = str(uuid.uuid4())
        artifact = Artifact(
            id=artifact_id,
            institution_id=institution_id,
            owner_id=owner_id,
            entity_type=entity_type,
            entity_id=entity_id,
            kind=kind,
            original_name=(file_name or "")[:255] or None,
            storage_path=build_storage_path(institution_id, entity_type, entity_id, artifact_id, ext),
            sha256=sha256,
            mime=mime_type or "application/octet-stream",
            size_bytes=len(data),
            security_status=scan_result,
            is_active=True,
            expires_at=(
                datetime.now(UTC).replace(tzinfo=None) + timedelta(days=policy.ttl_days)
                if policy.ttl_days
                else None
            ),
        )
        stamp_instance(artifact)

        try:
            await get_object_store().put(artifact.storage_path, data, artifact.mime)
        except Exception:
            await _release(
                session,
                institution_id=institution_id,
                user_id=owner_id,
                kind=kind,
                size=len(data),
            )
            raise ArtifactServiceError("STORAGE_UNAVAILABLE", "Object storage unavailable", 503)

        session.add(artifact)
        await record_tenant_audit(
            session,
            institution_id=institution_id,
            actor_id=actor_id or owner_id,
            action="ARTIFACT_UPLOADED",
            target_id=artifact_id,
            detail={
                "kind": kind,
                "entity_type": entity_type,
                "size_bytes": len(data),
                "sha256": sha256,
            },
        )
        return artifact

    @staticmethod
    async def get_for_read(
        session: Any, *, artifact_id: str, actor_id: str, role: str
    ) -> Artifact:
        institution_id = _tenant_id()
        artifact = (
            await session.execute(
                scope_select(select(Artifact), Artifact).where(
                    Artifact.id == artifact_id, Artifact.is_active.is_(True)
                )
            )
        ).scalar_one_or_none()
        if artifact is None or not belongs_to_current_tenant(artifact):
            raise ArtifactServiceError("ARTIFACT_NOT_FOUND", "Artifact not found", 404)

        privileged = role in {
            "admin", "institution_admin", "super_admin", "hod", "principal", "faculty"
        }
        if artifact.owner_id != actor_id and not privileged:
            raise ArtifactServiceError("ARTIFACT_FORBIDDEN", "Access denied", 403)
        if artifact.institution_id != institution_id:
            raise ArtifactServiceError("ARTIFACT_NOT_FOUND", "Artifact not found", 404)
        return artifact

    @staticmethod
    async def get_url(
        session: Any, *, artifact_id: str, actor_id: str, role: str
    ) -> dict[str, Any]:
        artifact = await ArtifactService.get_for_read(
            session, artifact_id=artifact_id, actor_id=actor_id, role=role
        )
        try:
            policy = policy_for(artifact.kind)
            if settings.STORAGE_ADAPTER.strip().lower() == "local":
                # The local dev adapter cannot issue signed URLs; the router
                # serves the bytes through the same tenant-scoped ledger row.
                url = f"/api/v1/artifacts/{artifact.id}/content"
            else:
                url = await get_object_store().presign(
                    artifact.storage_path, seconds=policy.presign_seconds
                )
        except ArtifactPolicyError as exc:
            raise ArtifactServiceError(exc.code, exc.message) from exc
        except Exception as exc:
            raise ArtifactServiceError("STORAGE_UNAVAILABLE", "Object storage unavailable", 503) from exc

        await record_tenant_audit(
            session,
            institution_id=artifact.institution_id,
            actor_id=actor_id,
            action="ARTIFACT_URL_ISSUED",
            target_id=artifact.id,
            detail={"key": artifact.storage_path, "expires_in": policy.presign_seconds},
        )
        return {"url": url, "expires_in": policy.presign_seconds}

    @staticmethod
    async def list_for_entity(
        session: Any, *, entity_type: str, entity_id: str
    ) -> list[Artifact]:
        validate_entity_type(entity_type)
        rows = (
            await session.execute(
                scope_select(select(Artifact), Artifact).where(
                    Artifact.entity_type == entity_type,
                    Artifact.entity_id == entity_id,
                    Artifact.is_active.is_(True),
                )
            )
        ).scalars().all()
        return list(rows)

    @staticmethod
    async def bind(
        session: Any,
        *,
        artifact_ids: list[str],
        entity_type: str,
        entity_id: str,
        actor_id: str,
    ) -> None:
        validate_entity_type(entity_type)
        if not artifact_ids:
            return
        rows = (
            await session.execute(
                scope_select(select(Artifact), Artifact).where(Artifact.id.in_(artifact_ids))
            )
        ).scalars().all()
        if len(rows) != len(set(artifact_ids)):
            raise ArtifactServiceError("ARTIFACT_NOT_FOUND", "Artifact not found", 404)
        for row in rows:
            if row.entity_id not in (None, "unbound"):
                raise ArtifactServiceError("ARTIFACT_ALREADY_BOUND", "Artifact already bound", 409)
            row.entity_id = entity_id
            row.entity_type = entity_type
            await record_tenant_audit(
                session,
                institution_id=row.institution_id,
                actor_id=actor_id,
                action="ARTIFACT_BOUND",
                target_id=row.id,
                detail={"entity_type": entity_type, "entity_id": entity_id},
            )

    @staticmethod
    async def soft_delete(
        session: Any, *, artifact_id: str, actor_id: str
    ) -> None:
        artifact = await ArtifactService.get_for_read(
            session, artifact_id=artifact_id, actor_id=actor_id, role="admin"
        )
        artifact.is_active = False
        await _release(
            session,
            institution_id=artifact.institution_id,
            user_id=artifact.owner_id,
            kind=artifact.kind,
            size=artifact.size_bytes,
        )
        await record_tenant_audit(
            session,
            institution_id=artifact.institution_id,
            actor_id=actor_id,
            action="ARTIFACT_DELETED",
            target_id=artifact.id,
            detail={"key": artifact.storage_path},
        )

    @staticmethod
    async def purge_unbound(session: Any, *, older_than_hours: int = 24) -> int:
        """Platform seam. Call inside system_context(); no tenant context here."""
        cutoff = datetime.now(UTC) - timedelta(hours=older_than_hours)
        rows = (
            await session.execute(
                select(Artifact).where(
                    Artifact.entity_id == "unbound",
                    Artifact.created_at < cutoff,
                )
            )
        ).scalars().all()
        store = get_object_store()
        for row in rows:
            try:
                await store.delete(row.storage_path)
            except Exception:
                continue
            await _release(
                session,
                institution_id=row.institution_id,
                user_id=row.owner_id,
                kind=row.kind,
                size=row.size_bytes,
            )
            await session.delete(row)
        return len(rows)
