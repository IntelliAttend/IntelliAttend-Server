"""Section-scoped roll numbers — a proposal, never a silent decision.

A roll number becomes a student's identity, so a numbering table must not
quietly mint it. This service keeps a **human in the loop**:

* ``suggest`` reads the section's roll series and returns the next number as
  a proposal (read-only — it consumes nothing);
* a person reviews that proposal at enrolment and may accept or edit it;
* ``consume`` advances the series by one inside the enrolment transaction,
  once the enrolment is otherwise certain to succeed.

Tenant isolation is structural: both the section and the series are read with
``scope_select``, which filters by the current tenant and fails closed when
there is no context. No institution id is accepted from a request body.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy.errors import TenantContextMissingError
from app.core.tenancy.repository import scope_select
from app.models.department import Section
from app.models.student_profile import StudentProfile
from app.services.system.document_series_service import (
    DocumentSeriesError,
    DocumentSeriesService,
)

logger = logging.getLogger(__name__)

ROLL_SERIES_KEY = "roll"


class RollSectionNotFoundError(Exception):
    """The section does not exist in the current tenant."""


def scope_chain_for(section_id: str) -> str:
    """One series per section: sections keep their A/B/C identity across terms."""
    return f"section:{section_id}"


async def _section(session: AsyncSession, section_id: str) -> Section:
    row = (
        await session.execute(
            scope_select(select(Section).where(Section.id == section_id), Section)
        )
    ).scalar_one_or_none()
    if row is None:
        raise RollSectionNotFoundError(f"No section {section_id!r} in this institution")
    return row


async def suggest(session: AsyncSession, section_id: str) -> dict[str, Any]:
    """Return the next roll number proposal for a section. Consumes nothing."""
    section = await _section(session, section_id)
    fiscal = section.academic_year or ""
    scope = scope_chain_for(section_id)
    state = await DocumentSeriesService.current_state(
        session, ROLL_SERIES_KEY, scope, fiscal
    )

    common: dict[str, Any] = {
        "section_id": section_id,
        "section_name": section.name,
        "series_key": ROLL_SERIES_KEY,
        "scope_chain": scope,
        "fiscal_key": fiscal,
    }
    if state is None:
        return {
            **common,
            "configured": False,
            "active": False,
            "suggested_roll_number": None,
            "collision": False,
            "message": "No roll-number series configured for this section.",
        }

    suggested = state["preview_next"] if state["is_active"] else None
    collision = False
    if suggested:
        # Read-only check: surface a colliding proposal to the person rather
        # than letting enrolment fail late with a cryptic uniqueness error.
        collision = (
            await session.execute(
                scope_select(
                    select(StudentProfile.id).where(
                        StudentProfile.roll_number == suggested
                    ),
                    StudentProfile,
                ).limit(1)
            )
        ).scalar_one_or_none() is not None

    message = (
        "Review and confirm this number, or enter a different one."
        if suggested and not collision
        else "This proposal is already used by a student — enter a different number."
        if collision
        else "The roll series for this section is inactive; enter a number manually."
    )
    return {
        **common,
        "configured": True,
        "active": bool(state["is_active"]),
        "suggested_roll_number": suggested,
        "last_issued_value": state["last_issued_value"],
        "format_locked": state["format_locked"],
        "collision": collision,
        "message": message,
    }


async def consume(session: AsyncSession, section_id: str | None) -> str | None:
    """Advance the section's roll series by one in the caller's transaction.

    Returns the consumed number, or ``None`` when the section has no active
    series. The series is advisory: a numbering failure must never leave a
    half-enrolled student, so it is logged and enrolment continues.
    """
    if not section_id:
        return None
    try:
        section = await _section(session, section_id)
        fiscal = section.academic_year or ""
        scope = scope_chain_for(section_id)
        state = await DocumentSeriesService.current_state(
            session, ROLL_SERIES_KEY, scope, fiscal
        )
        if state is None or not state["is_active"]:
            return None
        result = await DocumentSeriesService.allocate(
            series_key=ROLL_SERIES_KEY,
            scope_chain=scope,
            fiscal_key=fiscal,
            auto_ensure=False,
            session=session,
        )
        return str(result["number"])
    except (RollSectionNotFoundError, TenantContextMissingError, DocumentSeriesError) as exc:
        logger.warning("Roll series not advanced for section %s: %s", section_id, exc)
        return None


__all__ = [
    "ROLL_SERIES_KEY",
    "RollSectionNotFoundError",
    "consume",
    "scope_chain_for",
    "suggest",
]
