"""Authority document — a versioned official notice on the timeline.

The college publishes notices through WhatsApp/PDF: holidays, exam series,
fee windows, substitute subjects, timetables. The server records the source,
validates it, and only then publishes the derived timeline items. Corrections
create a new version; the old one is superseded, never rewritten.
"""

from datetime import UTC, date, datetime

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

DOCUMENT_TYPES = (
    "holiday",
    "exam_series",
    "timetable",
    "substitute",
    "event",
    "fee_schedule",
    "result",
    "other",
)
DOCUMENT_STATUSES = ("received", "validated", "published", "superseded", "rejected")
SOURCE_CHANNELS = ("whatsapp", "email", "portal", "manual", "pdf")

_JSON = JSONB().with_variant(JSON, "sqlite")


class AuthorityDocument(Base):
    __tablename__ = "authority_documents"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    document_type: Mapped[str] = mapped_column(String(30), nullable=False, default="other")
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    source_channel: Mapped[str] = mapped_column(String(20), nullable=False, default="manual")
    source_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    file_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    file_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    declared_on: Mapped[date] = mapped_column(Date, nullable=False)
    published_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="received")
    version_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    supersedes_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("authority_documents.id", ondelete="SET NULL"), nullable=True
    )
    payload: Mapped[dict] = mapped_column(_JSON, nullable=False, default=dict)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    declared_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        UniqueConstraint(
            "institution_id", "file_hash", name="uq_authority_documents_source_hash"
        ),
        UniqueConstraint(
            "institution_id", "document_type", "title", "version_no",
            name="uq_authority_documents_title_version",
        ),
        CheckConstraint(
            "document_type IN ('holiday', 'exam_series', 'timetable', 'substitute',"
            " 'event', 'fee_schedule', 'result', 'other')",
            name="ck_authority_documents_type",
        ),
        CheckConstraint(
            "status IN ('received', 'validated', 'published', 'superseded', 'rejected')",
            name="ck_authority_documents_status",
        ),
        CheckConstraint(
            "source_channel IN ('whatsapp', 'email', 'portal', 'manual', 'pdf')",
            name="ck_authority_documents_channel",
        ),
        CheckConstraint(
            "effective_to IS NULL OR effective_from IS NULL OR effective_to >= effective_from",
            name="ck_authority_documents_bounds",
        ),
        Index("ix_authority_documents_tenant_type", "institution_id", "document_type"),
        Index("ix_authority_documents_status", "institution_id", "status"),
        Index("ix_authority_documents_supersedes", "supersedes_id"),
    )
