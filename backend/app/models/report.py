"""Report definitions, columns, templates and saved views.

The idea: **a report is data, not a page.**

SKOOL4U has 212 report types, each a hand-written screen wired to a stored
procedure. Every new report there is a code change, a deployment, and a
second thing to get wrong.

Here a report is four rows:

  report_definitions   what the report is, and which entity it reads
  report_column_defs   the columns, their order, and any computed column
  report_templates     how it renders (html, csv, xlsx, ...)
  report_saved_views   one person's column selection for one scope

So a school asking for "the dues list but with the campus column first and
the fee-head breakdown hidden" is a **saved view**, not a feature request.
And a genuinely new report is a definition plus columns - no code, no
deployment.

Columns may be plain fields or computed. A computed column is a formula
over the row: ``agreed - paid``, ``ROUND(percentage, 1)``, ``IF(marks > 40,
"pass", "fail")``. That is how the incumbent's per-campus configurable
columns work, made general.
"""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _uuid() -> str:
    return uuid4().hex


class ReportDefinition(Base):
    """A report the platform can produce."""

    __tablename__ = "report_definitions"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    code: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
        unique=True,
        index=True,
        comment="Stable key, e.g. 'fee.dues'. Globally unique across the platform.",
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    module_code: Mapped[str] = mapped_column(
        String(40), nullable=False, default="admin_console", index=True
    )
    entity: Mapped[str] = mapped_column(
        String(60),
        nullable=False,
        comment="Which entity the report reads, e.g. 'fee_receipt'.",
    )
    scope_type: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="institution",
        comment="institution | campus | department | programme",
    )
    scope_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    default_columns: Mapped[list[str]] = mapped_column(
        JSONB().with_variant(JSON, "sqlite"),
        nullable=False,
        default=list,
        server_default=text("'[]'"),
        comment="Column keys shown by default, in order.",
    )
    default_filters: Mapped[dict[str, Any]] = mapped_column(
        JSONB().with_variant(JSON, "sqlite"),
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
        comment="Filters applied unless the caller overrides them.",
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class ReportColumnDef(Base):
    """One column of a report - a field, or a formula over the row."""

    __tablename__ = "report_column_defs"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    report_code: Mapped[str] = mapped_column(
        String(80), ForeignKey("report_definitions.code", ondelete="CASCADE"), nullable=False, index=True
    )
    column_key: Mapped[str] = mapped_column(String(60), nullable=False)
    label: Mapped[str] = mapped_column(String(150), nullable=False)
    source_field: Mapped[str | None] = mapped_column(
        String(60), nullable=True, comment="The entity field to read. Null when the column is computed."
    )
    formula: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="Computed column: an expression over the row's fields.",
    )
    data_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="string", comment="string | int | float | date | bool"
    )
    group_name: Mapped[str | None] = mapped_column(
        String(60), nullable=True, index=True, comment="Column group, for grouped headers."
    )
    width: Mapped[int] = mapped_column(Integer, nullable=False, default=120)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_total: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        comment="Show the sum of this column in the totals row.",
    )
    is_visible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        Index(
            "uq_report_column_defs", "report_code", "column_key", unique=True
        ),
    )


class ReportTemplate(Base):
    """How a report renders."""

    __tablename__ = "report_templates"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    report_code: Mapped[str] = mapped_column(
        String(80), ForeignKey("report_definitions.code", ondelete="CASCADE"), nullable=False, index=True
    )
    renderer: Mapped[str] = mapped_column(
        String(30), nullable=False, default="json", comment="json | csv | xlsx | html"
    )
    template_ref: Mapped[str | None] = mapped_column(
        String(255), nullable=True, comment="Renderer-specific template reference."
    )
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class ReportSavedView(Base):
    """One person's column selection for one report at one scope."""

    __tablename__ = "report_saved_views"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    report_code: Mapped[str] = mapped_column(
        String(80), ForeignKey("report_definitions.code", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True, index=True, comment="Null for a shared view."
    )
    scope_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="institution"
    )
    scope_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    visible_columns: Mapped[list[str]] = mapped_column(
        JSONB().with_variant(JSON, "sqlite"),
        nullable=False,
        default=list,
        server_default=text("'[]'"),
        comment="Column keys, in the order this person wants them.",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    __table_args__ = (
        Index(
            "uq_report_saved_views",
            "report_code",
            "user_id",
            "scope_type",
            "scope_id",
            "name",
            unique=True,
        ),
    )
