"""Subject resolvers — turn a person reference into canonical card fields.

One resolver per family of roles; the engine never branches on role for its
own behaviour, it only picks a data source. Staff without a profile (watchman,
principal in small tenants) fall back to the user row.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.department import Department, Section
from app.models.faculty_profile import FacultyProfile
from app.models.student_profile import StudentProfile
from app.models.user import User
from app.modules.id_cards.errors import SubjectNotFoundError

_STAFF_ROLES = frozenset({"faculty", "hod", "principal", "admin", "registrar", "watchman"})


async def _tenant_entity(session, model, entity_id: str | None, institution_id: str):
    """Fetch a reference row only if it belongs to the resolved subject's tenant."""
    if not entity_id:
        return None
    return (
        await session.execute(
            select(model).where(
                model.id == entity_id,
                model.institution_id == institution_id,
            )
        )
    ).scalar_one_or_none()


async def resolve_subject(
    session: AsyncSession, *, institution_id: str, person_id: str, role: str
) -> dict[str, Any]:
    """Resolve a tenant-local person into a normalised, print-ready mapping."""
    user = (
        await session.execute(
            select(User).where(
                User.id == person_id,
                User.institution_id == institution_id,
                User.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    if user is None:
        raise SubjectNotFoundError(person_id)

    base: dict[str, Any] = {
        "person_id": user.id,
        "role": user.role,
        "name": user.name,
        "email": user.email,
        "phone": user.phone,
        "auth_status": user.auth_status,
    }

    if role == "student":
        profile = (
            await session.execute(
                select(StudentProfile).where(
                    StudentProfile.user_id == user.id,
                    StudentProfile.institution_id == institution_id,
                )
            )
        ).scalar_one_or_none()
        if profile is not None:
            base.update(
                {
                    "roll_number": profile.roll_number,
                    "enrollment_year": profile.enrollment_year,
                    "year": profile.year,
                    "department_id": profile.department_id,
                    "section_id": profile.section_id,
                    "admission_type": profile.admission_type,
                }
            )
            if profile.department_id:
                dept = await _tenant_entity(
                    session, Department, profile.department_id, institution_id
                )
                base["department"] = getattr(dept, "name", None)
            if profile.section_id:
                section = await _tenant_entity(
                    session, Section, profile.section_id, institution_id
                )
                base["section"] = getattr(section, "name", None)
        return base

    if role in _STAFF_ROLES:
        profile = (
            await session.execute(
                select(FacultyProfile).where(
                    FacultyProfile.user_id == user.id,
                    FacultyProfile.institution_id == institution_id,
                )
            )
        ).scalar_one_or_none()
        if profile is not None:
            base.update(
                {
                    "employee_id": profile.employee_id,
                    "designation": profile.designation,
                    "department_id": profile.department_id,
                }
            )
            if profile.department_id:
                dept = await _tenant_entity(
                    session, Department, profile.department_id, institution_id
                )
                base["department"] = getattr(dept, "name", None)
        else:
            base["designation"] = role.replace("_", " ").title()
            if user.department_id:
                dept = await _tenant_entity(
                    session, Department, user.department_id, institution_id
                )
                base["department"] = getattr(dept, "name", None)
        return base

    # Unknown role: user fields only. Never invent profile data.
    return base


def to_http_error(exc: SubjectNotFoundError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=exc.as_detail())
