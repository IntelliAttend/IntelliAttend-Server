"""Exam series — the published, versioned authority for an examination cycle.

The MRCET notices are series-based: regulation (R18/R20/R22/R24/R25), exam kind
(mid/regular/supplementary/honors), eligible admitted batches, a fee window and
a result-release time. An ExamSeries captures that identity once; individual
`exam_sessions` are the dated/timed rows that belong to it.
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
    Time,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

EXAM_SERIES_KINDS = ("mid", "regular", "supplementary", "honors")
EXAM_SERIES_STATUSES = ("draft", "published", "superseded", "cancelled")

_JSON = JSONB().with_variant(JSON, "sqlite")


class ExamSeries(Base):
    __tablename__ = "exam_series"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    term_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("academic_terms.id", ondelete="RESTRICT"), nullable=False
    )
    regulation_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("regulations.id", ondelete="SET NULL"), nullable=True
    )
    program_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("programs.id", ondelete="SET NULL"), nullable=True
    )

    code: Mapped[str] = mapped_column(String(50), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    exam_kind: Mapped[str] = mapped_column(String(20), nullable=False, default="regular")
    eligible_batches: Mapped[list] = mapped_column(_JSON, nullable=False, default=list)
    session_windows: Mapped[list] = mapped_column(
        _JSON, nullable=False, default=lambda: ["FN", "AN"]
    )

    starts_on: Mapped[date] = mapped_column(Date, nullable=False)
    ends_on: Mapped[date] = mapped_column(Date, nullable=False)
    fee_start_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    fee_end_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    fee_late_slabs: Mapped[list] = mapped_column(_JSON, nullable=False, default=list)
    hall_ticket_rule: Mapped[dict] = mapped_column(_JSON, nullable=False, default=dict)

    result_release_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    result_release_note: Mapped[str | None] = mapped_column(String(200), nullable=True)

    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")
    version_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    source_notice_ref: Mapped[str | None] = mapped_column(String(200), nullable=True)
    source_document_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("authority_documents.id", ondelete="SET NULL"),
        nullable=True,
    )
    effective_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_by: Mapped[str | None] = mapped_column(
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
            "institution_id", "code", "version_no", name="uq_exam_series_code_version"
        ),
        CheckConstraint(
            "exam_kind IN ('mid', 'regular', 'supplementary', 'honors')",
            name="ck_exam_series_kind",
        ),
        CheckConstraint(
            "status IN ('draft', 'published', 'superseded', 'cancelled')",
            name="ck_exam_series_status",
        ),
        CheckConstraint("ends_on >= starts_on", name="ck_exam_series_bounds"),
        CheckConstraint(
            "fee_end_on IS NULL OR fee_start_on IS NULL OR fee_end_on >= fee_start_on",
            name="ck_exam_series_fee_bounds",
        ),
        Index("ix_exam_series_tenant_term", "institution_id", "term_id"),
        Index("ix_exam_series_lookup", "institution_id", "starts_on", "ends_on"),
        Index("ix_exam_series_status", "institution_id", "status"),
    )
