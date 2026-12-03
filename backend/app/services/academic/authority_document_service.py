"""Authority document intake — source notice to published timeline truth."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timekernel.clock import clock_for_timezone
from app.models.authority_document import (
    DOCUMENT_TYPES,
    SOURCE_CHANNELS,
    AuthorityDocument,
)
from app.models.institution import Institution
from app.services.academic.timeline_clash_service import TimelineClashService


class AuthorityDocumentError(ValueError):
    """Invalid authority document data or transition."""


@dataclass(frozen=True)
class AuthorityDocumentInput:
    document_type: str
    title: str
    declared_on: date
    source_channel: str = "manual"
    source_ref: str | None = None
    file_hash: str | None = None
    file_path: str | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    payload: dict[str, Any] | None = None
    notes: str | None = None
    supersedes_id: int | None = None

    def validate(self) -> None:
        if self.document_type not in DOCUMENT_TYPES:
            raise AuthorityDocumentError(f"document_type must be one of {sorted(DOCUMENT_TYPES)}")
        if self.source_channel not in SOURCE_CHANNELS:
            raise AuthorityDocumentError(f"source_channel must be one of {sorted(SOURCE_CHANNELS)}")
        if not self.title or not self.title.strip():
            raise AuthorityDocumentError("title must not be empty")
        if self.file_hash and len(self.file_hash) not in (32, 64):
            raise AuthorityDocumentError("file_hash must be a 32- or 64-character digest")
        if self.effective_to and self.effective_from and self.effective_to < self.effective_from:
            raise AuthorityDocumentError("effective_to must not precede effective_from")


PUBLISHABLE_TYPES = ("holiday", "exam_series", "timetable", "substitute", "fee_schedule", "result")


def assert_authority_document_authority(ctx: Any) -> None:
    """Calendar authority: admin/principal, plus exam cell for exam notices."""
    from app.core.timekernel.registry import CATEGORIES

    role = (getattr(ctx, "role", "") or "").lower()
    if role not in CATEGORIES["exam"].authority_roles:
        raise PermissionError(f"Role {role!r} may not manage authority documents")


class AuthorityDocumentService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def serialize(row: AuthorityDocument) -> dict[str, Any]:
        return {
            "id": row.id,
            "institution_id": row.institution_id,
            "document_type": row.document_type,
            "title": row.title,
            "source_channel": row.source_channel,
            "source_ref": row.source_ref,
            "file_hash": row.file_hash,
            "file_path": row.file_path,
            "declared_on": row.declared_on.isoformat(),
            "published_on": row.published_on.isoformat() if row.published_on else None,
            "effective_from": row.effective_from.isoformat() if row.effective_from else None,
            "effective_to": row.effective_to.isoformat() if row.effective_to else None,
            "status": row.status,
            "version_no": row.version_no,
            "supersedes_id": row.supersedes_id,
            "payload": dict(row.payload or {}),
            "notes": row.notes,
            "declared_by": row.declared_by,
        }

    async def _clock_for(self, tenant_id: str):
        timezone_name = await self.session.scalar(
            select(Institution.timezone).where(Institution.id == tenant_id)
        )
        return clock_for_timezone(timezone_name)

    async def _get(self, tenant_id: str, document_id: int) -> AuthorityDocument | None:
        return await self.session.scalar(
            select(AuthorityDocument).where(
                AuthorityDocument.id == document_id,
                AuthorityDocument.institution_id == tenant_id,
            )
        )

    async def list(
        self, tenant_id: str, document_type: str | None = None
    ) -> list[dict[str, Any]]:
        stmt = select(AuthorityDocument).where(
            AuthorityDocument.institution_id == tenant_id
        )
        if document_type:
            stmt = stmt.where(AuthorityDocument.document_type == document_type)
        rows = (
            await self.session.scalars(
                stmt.order_by(AuthorityDocument.declared_on, AuthorityDocument.id)
            )
        ).all()
        return [self.serialize(row) for row in rows]

    async def get(self, tenant_id: str, document_id: int) -> dict[str, Any] | None:
        row = await self._get(tenant_id, document_id)
        return self.serialize(row) if row else None

    async def create(
        self, tenant_id: str, data: AuthorityDocumentInput, declared_by: str
    ) -> dict[str, Any]:
        data.validate()
        if data.file_hash:
            duplicate = await self.session.scalar(
                select(AuthorityDocument.id).where(
                    AuthorityDocument.institution_id == tenant_id,
                    AuthorityDocument.file_hash == data.file_hash,
                )
            )
            if duplicate is not None:
                raise AuthorityDocumentError("this source file has already been recorded")

        version = 1
        if data.supersedes_id is not None:
            previous = await self._get(tenant_id, data.supersedes_id)
            if previous is None:
                raise AuthorityDocumentError("supersedes_id does not belong to this institution")
            version = previous.version_no + 1
            previous.status = "superseded"

        row = AuthorityDocument(
            institution_id=tenant_id,
            version_no=version,
            status="received",
            declared_by=declared_by or None,
        )
        self._apply(row, data)
        self.session.add(row)
        await self.session.commit()
        await self.session.refresh(row)
        return self.serialize(row)

    def _apply(self, row: AuthorityDocument, data: AuthorityDocumentInput) -> None:
        row.document_type = data.document_type
        row.title = data.title.strip()
        row.source_channel = data.source_channel
        row.source_ref = data.source_ref
        row.file_hash = data.file_hash
        row.file_path = data.file_path
        row.declared_on = data.declared_on
        row.effective_from = data.effective_from
        row.effective_to = data.effective_to
        row.payload = dict(data.payload or {})
        row.notes = data.notes
        row.supersedes_id = data.supersedes_id
        row.updated_at = datetime.now(UTC)

    async def validate_document(
        self, tenant_id: str, document_id: int
    ) -> dict[str, Any]:
        row = await self._get(tenant_id, document_id)
        if row is None:
            raise LookupError("Authority document not found")
        if row.status not in ("received", "validated"):
            raise AuthorityDocumentError("only received documents can be validated")
        if row.document_type in PUBLISHABLE_TYPES:
            await TimelineClashService(self.session).assert_no_exam_clashes(tenant_id)
        row.status = "validated"
        await self.session.commit()
        await self.session.refresh(row)
        return self.serialize(row)

    async def publish(self, tenant_id: str, document_id: int) -> dict[str, Any]:
        row = await self._get(tenant_id, document_id)
        if row is None:
            raise LookupError("Authority document not found")
        if row.status not in ("received", "validated"):
            raise AuthorityDocumentError("only received or validated documents can be published")
        if row.document_type in PUBLISHABLE_TYPES:
            await TimelineClashService(self.session).assert_no_exam_clashes(tenant_id)
        clock = await self._clock_for(tenant_id)
        row.published_on = clock.today()
        row.status = "published"
        await self.session.commit()
        await self.session.refresh(row)
        return self.serialize(row)

    async def reject(self, tenant_id: str, document_id: int, reason: str | None) -> dict[str, Any]:
        row = await self._get(tenant_id, document_id)
        if row is None:
            raise LookupError("Authority document not found")
        if row.status == "published":
            raise AuthorityDocumentError("a published document must be superseded, not rejected")
        row.status = "rejected"
        row.notes = reason or row.notes
        await self.session.commit()
        await self.session.refresh(row)
        return self.serialize(row)
