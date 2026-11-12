"""AcademicsService - grades, report cards and transcripts.

The academic record of a student, which is what a report card is and what a
transcript is.

The distinction matters:

  report card   one student, one period, every subject, with a total, a
                percentage and a grade
  transcript    every mark a student ever earned, as a ledger

Both are built from the same marks, and both use the tenant's **grade
scale** - so the pass mark is configuration. One school passes at 33%,
another at 40%, and a programme can carry its own scale. No branch
anywhere.

The grade scale is three levels, which is what a school actually needs:

  scale   "Term 1, Class 8"
    band  "Distinction"  75..100
    band  "Pass"         40..74.99
    band  "Fail"          0..39.99
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select, stamp_instance
from app.models.exam import (
    ExamCycle,
    ExamMark,
    ExamRegistration,
    ExamSubject,
    GradeBand,
    GradeScale,
)

logger = logging.getLogger(__name__)


class AcademicsError(Exception):
    """Base class for academic failures."""


class AcademicsNotFoundError(AcademicsError):
    """No scale, cycle, registration or marks matched."""


class AcademicsStateError(AcademicsError):
    """The operation is not legal in the current state."""


def _round(value: float) -> float:
    return round(float(value or 0) + 1e-9, 2)


class GradeScaleService:
    """Manage the tenant's grading schemes."""

    @staticmethod
    async def create_scale(
        *,
        code: str,
        name: str,
        bands: list[dict[str, Any]],
        passing_percentage: float = 33.0,
        scope_type: str = "institution",
        scope_id: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Create a scale and its bands. Idempotent on ``code``."""
        if not bands:
            raise AcademicsError("A grade scale needs at least one band")
        for band in bands:
            if float(band["min_percentage"]) > float(band["max_percentage"]):
                raise AcademicsError(
                    f"Band {band.get('code')!r} has min above max percentage"
                )

        if session is not None:
            return await GradeScaleService._create_scale_in(
                session,
                code=code,
                name=name,
                bands=bands,
                passing_percentage=passing_percentage,
                scope_type=scope_type,
                scope_id=scope_id,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await GradeScaleService._create_scale_in(
                own,
                code=code,
                name=name,
                bands=bands,
                passing_percentage=passing_percentage,
                scope_type=scope_type,
                scope_id=scope_id,
            )
            await own.commit()
            return out

    @staticmethod
    async def _create_scale_in(
        session: AsyncSession,
        *,
        code: str,
        name: str,
        bands: list[dict[str, Any]],
        passing_percentage: float,
        scope_type: str,
        scope_id: str | None,
    ) -> dict[str, Any]:
        scale = (
            await session.execute(
                scope_select(select(GradeScale).where(GradeScale.code == code), GradeScale)
            )
        ).scalar_one_or_none()
        if scale is None:
            scale = GradeScale(
                code=code,
                name=name,
                scope_type=scope_type,
                scope_id=scope_id,
                passing_percentage=passing_percentage,
                is_active=True,
            )
            stamp_instance(scale)
            session.add(scale)
        else:
            scale.name = name
            scale.passing_percentage = passing_percentage
            scale.scope_type = scope_type
            scale.scope_id = scope_id
            scale.is_active = True
        await session.flush()

        for order, band in enumerate(bands):
            key = str(band.get("code"))
            existing = (
                await session.execute(
                    scope_select(
                        select(GradeBand).where(
                            GradeBand.grade_scale_id == scale.id,
                            GradeBand.code == key,
                        ),
                        GradeBand,
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                existing = GradeBand(grade_scale_id=scale.id, code=key)
                stamp_instance(existing)
                session.add(existing)
            existing.name = str(band.get("name") or key)
            existing.min_percentage = float(band["min_percentage"])
            existing.max_percentage = float(band["max_percentage"])
            existing.grade_point = band.get("grade_point")
            existing.is_passing = bool(band.get("is_passing", False))
            existing.sort_order = order
        await session.flush()
        return {"id": scale.id, "code": scale.code, "name": scale.name, "bands": len(bands)}

    @staticmethod
    async def list_scales(session: AsyncSession) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                scope_select(
                    select(GradeScale).where(GradeScale.is_active.is_(True)),
                    GradeScale,
                ).order_by(GradeScale.code)
            )
        ).scalars().all()
        out = []
        for scale in rows:
            bands = list(
                (
                    await session.execute(
                        scope_select(
                            select(GradeBand)
                            .where(GradeBand.grade_scale_id == scale.id)
                            .order_by(GradeBand.sort_order),
                            GradeBand,
                        )
                    )
                )
                .scalars()
                .all()
            )
            out.append(
                {
                    "id": scale.id,
                    "code": scale.code,
                    "name": scale.name,
                    "scope_type": scale.scope_type,
                    "scope_id": scale.scope_id,
                    "passing_percentage": scale.passing_percentage,
                    "bands": [
                        {
                            "code": b.code,
                            "name": b.name,
                            "min_percentage": b.min_percentage,
                            "max_percentage": b.max_percentage,
                            "grade_point": b.grade_point,
                            "is_passing": b.is_passing,
                        }
                        for b in bands
                    ],
                }
            )
        return out

    @staticmethod
    async def resolve(
        session: AsyncSession,
        *,
        scope_type: str = "programme",
        scope_id: str | None = None,
    ) -> GradeScale | None:
        """The scale that applies to a scope, most specific first."""
        stmt = scope_select(
            select(GradeScale).where(GradeScale.is_active.is_(True)), GradeScale
        )
        rows = list((await session.execute(stmt)).scalars().all())
        if not rows:
            return None

        order = {"programme": 0, "department": 1, "campus": 2, "institution": 3}
        exact = [
            r
            for r in rows
            if r.scope_type == scope_type and r.scope_id == scope_id and scope_id is not None
        ]
        if exact:
            return sorted(exact, key=lambda r: r.created_at)[-1]

        fallback = [r for r in rows if r.scope_type == "institution"]
        if fallback:
            return sorted(fallback, key=lambda r: r.created_at)[-1]
        return sorted(rows, key=lambda r: order.get(r.scope_type, 9))[0]

    @staticmethod
    async def band_for(
        session: AsyncSession, scale: GradeScale, percentage: float
    ) -> GradeBand | None:
        """The band a percentage falls into, most demanding first."""
        bands = list(
            (
                await session.execute(
                    scope_select(
                        select(GradeBand)
                        .where(GradeBand.grade_scale_id == scale.id)
                        .order_by(GradeBand.sort_order),
                        GradeBand,
                    )
                )
            )
            .scalars()
            .all()
        )
        for band in sorted(bands, key=lambda b: b.min_percentage, reverse=True):
            if band.min_percentage <= percentage <= band.max_percentage:
                return band
        return None


class ReportCardService:
    """Build a report card for a student, or a set for a section."""

    @staticmethod
    async def build(
        *,
        student_id: str,
        exam_cycle_id: str,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """One student's report card for one exam."""
        if session is not None:
            return await ReportCardService._build_in(
                session, student_id=student_id, exam_cycle_id=exam_cycle_id
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await ReportCardService._build_in(
                own, student_id=student_id, exam_cycle_id=exam_cycle_id
            )
            return out

    @staticmethod
    async def _build_in(
        session: AsyncSession, *, student_id: str, exam_cycle_id: str
    ) -> dict[str, Any]:
        cycle = (
            await session.execute(
                scope_select(
                    select(ExamCycle).where(ExamCycle.id == exam_cycle_id), ExamCycle
                )
            )
        ).scalar_one_or_none()
        if cycle is None:
            raise AcademicsNotFoundError(f"No exam cycle {exam_cycle_id!r}")

        registration = (
            await session.execute(
                scope_select(
                    select(ExamRegistration).where(
                        ExamRegistration.exam_cycle_id == exam_cycle_id,
                        ExamRegistration.student_id == student_id,
                    ),
                    ExamRegistration,
                )
            )
        ).scalar_one_or_none()
        if registration is None:
            raise AcademicsNotFoundError(
                f"Student {student_id!r} is not registered for cycle {exam_cycle_id!r}"
            )

        subjects = list(
            (
                await session.execute(
                    scope_select(
                        select(ExamSubject).where(
                            ExamSubject.exam_cycle_id == exam_cycle_id
                        ),
                        ExamSubject,
                    )
                )
            )
            .scalars()
            .all()
        )
        marks = list(
            (
                await session.execute(
                    scope_select(
                        select(ExamMark).where(
                            ExamMark.exam_cycle_id == exam_cycle_id,
                            ExamMark.registration_id == registration.id,
                        ),
                        ExamMark,
                    )
                )
            )
            .scalars().all()
        )
        mark_by_subject = {m.exam_subject_id: m for m in marks}

        scale = await GradeScaleService.resolve(
            session, scope_type="programme", scope_id=cycle.programme_id
        )
        passing = (
            cycle.passing_percentage
            if cycle.passing_percentage is not None
            else (scale.passing_percentage if scale else 0.0)
        )

        rows: list[dict[str, Any]] = []
        obtained_total = 0.0
        max_total = 0.0
        for subject in subjects:
            mark = mark_by_subject.get(subject.id)
            obtained = float(mark.marks_obtained) if mark and mark.marks_obtained is not None else None
            max_marks = float(subject.max_marks)
            max_total += max_marks
            if obtained is not None:
                obtained_total += obtained
            percentage = (
                _round(obtained / max_marks * 100) if obtained is not None and max_marks else None
            )
            band = (
                await GradeScaleService.band_for(session, scale, percentage)
                if (scale and percentage is not None)
                else None
            )
            rows.append(
                {
                    "subject_code": subject.subject_code,
                    "subject_name": subject.name,
                    "max_marks": max_marks,
                    "marks_obtained": obtained,
                    "percentage": percentage,
                    "grade": band.code if band else None,
                    "grade_name": band.name if band else None,
                    "grade_point": band.grade_point if band else None,
                    "is_pass": (percentage is not None and percentage >= float(passing)),
                    "remark": mark.remarks if mark else None,
                }
            )

        percentage = _round(obtained_total / max_total * 100) if max_total else 0.0
        band = (
            await GradeScaleService.band_for(session, scale, percentage) if scale else None
        )

        return {
            "student_id": student_id,
            "roll_number": registration.roll_number,
            "exam_cycle_id": exam_cycle_id,
            "exam_name": cycle.name,
            "academic_year": cycle.academic_year,
            "is_absent": registration.is_absent,
            "subjects": rows,
            "total_obtained": _round(obtained_total),
            "total_maximum": _round(max_total),
            "percentage": percentage,
            "grade": band.code if band else None,
            "grade_name": band.name if band else None,
            "is_pass": percentage >= float(passing),
            "passing_percentage": passing,
            "scale": scale.code if scale else None,
            "generated_at": datetime.now(UTC).isoformat(),
        }

    @staticmethod
    async def build_for_section(
        *,
        exam_cycle_id: str,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Every candidate's report card for one cycle."""
        if session is not None:
            return await ReportCardService._build_for_section_in(session, exam_cycle_id)
        factory = get_session_factory()
        async with factory() as own:
            return await ReportCardService._build_for_section_in(own, exam_cycle_id)

    @staticmethod
    async def _build_for_section_in(
        session: AsyncSession, exam_cycle_id: str
    ) -> dict[str, Any]:
        registrations = list(
            (
                await session.execute(
                    scope_select(
                        select(ExamRegistration).where(
                            ExamRegistration.exam_cycle_id == exam_cycle_id
                        ),
                        ExamRegistration,
                    )
                )
            )
            .scalars().all()
        )
        cards = []
        for registration in registrations:
            try:
                cards.append(
                    await ReportCardService._build_in(
                        session,
                        student_id=registration.student_id,
                        exam_cycle_id=exam_cycle_id,
                    )
                )
            except AcademicsNotFoundError:
                continue
        return {
            "exam_cycle_id": exam_cycle_id,
            "count": len(cards),
            "cards": cards,
        }


class TranscriptService:
    """Every mark a student ever earned."""

    @staticmethod
    async def build(
        *,
        student_id: str,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        if session is not None:
            return await TranscriptService._build_in(session, student_id)
        factory = get_session_factory()
        async with factory() as own:
            return await TranscriptService._build_in(own, student_id)

    @staticmethod
    async def _build_in(session: AsyncSession, student_id: str) -> dict[str, Any]:
        rows = (
            await session.execute(
                scope_select(
                    select(
                        ExamMark,
                        ExamSubject,
                        ExamCycle,
                        ExamRegistration,
                    )
                    .join(ExamSubject, ExamSubject.id == ExamMark.exam_subject_id)
                    .join(ExamCycle, ExamCycle.id == ExamMark.exam_cycle_id)
                    .join(
                        ExamRegistration,
                        ExamRegistration.id == ExamMark.registration_id,
                    )
                    .where(ExamRegistration.student_id == student_id)
                    .order_by(ExamCycle.exam_date, ExamSubject.name),
                    ExamMark,
                )
            )
        ).all()

        entries = [
            {
                "exam": cycle.name,
                "exam_date": cycle.exam_date.isoformat() if cycle.exam_date else None,
                "academic_year": cycle.academic_year,
                "subject_code": subject.subject_code,
                "subject_name": subject.name,
                "max_marks": subject.max_marks,
                "marks_obtained": mark.marks_obtained,
                "grade": mark.grade,
                "remark": mark.remarks,
            }
            for mark, subject, cycle, registration in rows
        ]

        obtained = sum(
            float(e["marks_obtained"]) for e in entries if e["marks_obtained"] is not None
        )
        maximum = sum(float(e["max_marks"]) for e in entries if e["max_marks"] is not None)
        return {
            "student_id": student_id,
            "entries": entries,
            "count": len(entries),
            "total_obtained": _round(obtained),
            "total_maximum": _round(maximum),
            "percentage": _round(obtained / maximum * 100) if maximum else 0.0,
            "generated_at": datetime.now(UTC).isoformat(),
        }


__all__ = [
    "AcademicsError",
    "AcademicsNotFoundError",
    "AcademicsStateError",
    "GradeScaleService",
    "ReportCardService",
    "TranscriptService",
]
