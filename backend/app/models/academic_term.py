"""Academic term — which term a row belongs to, and when it runs.

Before this table, `academic_year` / `semester` were free-floating strings
on four tables with no dates and no notion of a current term, so "today"
had to be guessed from `datetime.now()`.

`starts_on` / `ends_on` carry `source`: `convention` means the platform
default (I-Sem Jul 1–Dec 31, II-Sem Jan 1–Jun 30) filled during the
backfill and still unconfirmed by the school; `confirmed` means the
institution supplied real dates; `observed` means bounds derived from
actual activity. Only `confirmed` dates are contractual.
"""

from datetime import UTC, date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class AcademicTerm(Base):
    __tablename__ = "academic_terms"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    code: Mapped[str] = mapped_column(String(30), nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    academic_year: Mapped[str] = mapped_column(String(9), nullable=False)
    semester: Mapped[str] = mapped_column(String(20), nullable=False)
    term_scheme: Mapped[str] = mapped_column(
        String(20), nullable=False, default="semester", server_default="semester"
    )
    term_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    starts_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    ends_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    source: Mapped[str] = mapped_column(String(20), nullable=False, default="convention")
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        UniqueConstraint(
            "institution_id",
            "academic_year",
            "semester",
            name="uq_academic_terms_inst_year_sem",
        ),
        UniqueConstraint("institution_id", "code", name="uq_academic_terms_code"),
        # Shape check (YYYY-YY), not the full digit regex: SQLite (test
        # suite) has no `~` operator. Migration 0048 keeps the strict
        # `academic_year ~ '^[0-9]{4}-[0-9]{2}$'` on PostgreSQL, where the
        # table is actually created.
        #
        # The previous SQLite form was WRONG: `length(...) = 9` with
        # dashes at positions 5 and 8. It rejected the intended value
        # ("2026-27", seven characters) and accepted a malformed one
        # ("2026-27-x"). Because the unit suite never inserted into this
        # table, nothing noticed - and the academic-term code paths were
        # effectively untested.
        #
        # `dialect="sqlite"` says what this is: the SQLite mirror of the
        # PostgreSQL constraint, not a portable substitute for it. The
        # equivalence is pinned by
        # tests/architecture/test_sqlite_postgres_constraints.py.
        CheckConstraint(
            "length(academic_year) = 7"
            " AND substr(academic_year, 5, 1) = '-'"
            " AND substr(academic_year, 1, 4) NOT GLOB '*[^0-9]*'"
            " AND substr(academic_year, 6, 2) NOT GLOB '*[^0-9]*'",
            name="ck_academic_terms_academic_year",
        ).ddl_if(dialect="sqlite"),
        CheckConstraint("trim(semester) <> ''", name="ck_academic_terms_semester"),
        CheckConstraint(
            "term_scheme IN ('annual', 'semester')", name="ck_academic_terms_term_scheme"
        ),
        CheckConstraint(
            "starts_on IS NULL OR ends_on IS NULL OR starts_on < ends_on",
            name="ck_academic_terms_bounds",
        ),
        CheckConstraint(
            "source IN ('observed', 'convention', 'confirmed')",
            name="ck_academic_terms_source",
        ),
        Index("ix_academic_terms_inst_dates", "institution_id", "starts_on", "ends_on"),
        Index(
            "uq_academic_terms_current",
            "institution_id",
            unique=True,
            postgresql_where=text("is_current"),
            # SQLite ignores postgresql_where and would otherwise create a
            # plain UNIQUE(institution_id), forbidding a second term on a
            # fresh test DB. Keep the partial semantics on both dialects.
            sqlite_where=text("is_current"),
        ),
    )
