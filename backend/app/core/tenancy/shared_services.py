"""Hard read-only cross-wing student directory lookups for shared-service providers."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Callable

from fastapi import HTTPException, status
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

import app.core.database as database
from app.core.tenancy.context import system_context

logger = logging.getLogger(__name__)


async def get_authorized_consumer_ids(
    session: AsyncSession, provider_institution_id: str, service_domain: str
) -> list[str]:
    """[provider] + active consumers in the SAME organization as the provider."""
    from sqlalchemy.exc import SQLAlchemyError

    from app.models.institution import Institution
    from app.models.org_shared_service import OrgSharedService

    try:
        provider = await session.get(Institution, provider_institution_id)
        if provider is None or provider.status == "archived" or not provider.organization_id:
            return [provider_institution_id]

        rows = (
            await session.execute(
                select(Institution.id)
                .join(
                    OrgSharedService,
                    OrgSharedService.consumer_institution_id == Institution.id,
                )
                .where(
                    OrgSharedService.organization_id == provider.organization_id,
                    OrgSharedService.provider_institution_id == provider_institution_id,
                    OrgSharedService.service_domain == service_domain,
                    OrgSharedService.status == "active",
                    Institution.organization_id == provider.organization_id,
                    Institution.status != "archived",
                )
            )
        ).scalars().all()
        return list(dict.fromkeys([provider_institution_id, *[str(i) for i in rows]]))
    except SQLAlchemyError:
        # Legacy/minimal schemas without org_shared_services fail closed to own tenant.
        return [provider_institution_id]


async def is_authorized_shared_consumer(
    provider_institution_id: str, consumer_institution_id: str, service_domain: str,
    *, session_factory: Callable | None = None,
) -> bool:
    if str(consumer_institution_id) == str(provider_institution_id):
        return True
    async with (session_factory or database.get_session_factory)()() as session:
        with system_context("shared-service-auth"):
            return str(consumer_institution_id) in await get_authorized_consumer_ids(
                session, provider_institution_id, service_domain
            )


@asynccontextmanager
async def shared_service_read_session(
    provider_institution_id: str, service_domain: str,
    *, session_factory: Callable | None = None,
) -> AsyncIterator[tuple[AsyncSession, list[str]]]:
    """Yield a READ-ONLY session and strictly verified institution IDs.

    Provider units can validate/display consumer-wing students but can never
    mutate a consumer wing's student or academic records.
    """
    factory = (session_factory or database.get_session_factory)()
    with system_context("shared-service-read"):
        async with factory() as session:
            authorized_ids = await get_authorized_consumer_ids(
                session, provider_institution_id, service_domain
            )
            is_postgres = session.bind is not None and session.bind.dialect.name == "postgresql"
            if is_postgres:
                await session.execute(text("SET LOCAL TRANSACTION READ ONLY"))
            logger.info(
                "shared_service_read: %s",
                service_domain,
                extra={"extra_info": {
                    "provider_institution_id": provider_institution_id,
                    "service_domain": service_domain,
                    "authorized_institution_ids": authorized_ids,
                    "read_only": is_postgres,
                }},
            )
            try:
                yield session, authorized_ids
            finally:
                await session.close()


def _student_projection(row: Any, profile: Any, section_name: str | None, admission_no: str | None, guardian_phone: str | None) -> dict[str, Any]:
    return {
        "id": row.id,
        "institution_id": row.institution_id,
        "full_name": row.name,
        "email": row.email,
        "admission_no": getattr(profile, "roll_number", None) or admission_no,
        "class_level": getattr(profile, "class_level", None),
        "section": section_name,
        "parent_contact": getattr(profile, "father_phone", None) or guardian_phone,
    }


async def resolve_shared_student(
    provider_institution_id: str,
    service_domain: str,
    student_id: str,
    student_institution_id: str | None = None,
    *, session_factory: Callable | None = None,
) -> dict[str, Any]:
    """Resolve a student from the provider or an authorized consumer wing."""
    from sqlalchemy.exc import SQLAlchemyError

    from app.models.admission import Admission
    from app.models.department import Section
    from app.models.student_profile import StudentProfile
    from app.models.user import User

    async with shared_service_read_session(
        provider_institution_id, service_domain, session_factory=session_factory
    ) as (session, authorized_ids):
        if student_institution_id is not None and str(student_institution_id) not in authorized_ids:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error_code": "SHARED_SERVICE_NOT_AUTHORIZED"},
            )
        row = (
            await session.execute(
                select(User).where(
                    User.id == student_id,
                    User.institution_id.in_(authorized_ids),
                    User.is_active.is_(True),
                    User.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if row is None:
            # Check whether the student exists in another institution at all,
            # so an unauthorized valid student fails 403 rather than 404.
            foreign = (
                await session.execute(select(User.institution_id).where(User.id == student_id))
            ).scalar_one_or_none()
            if foreign is not None:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"error_code": "SHARED_SERVICE_NOT_AUTHORIZED"},
                )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error_code": "STUDENT_NOT_FOUND"},
            )
        if student_institution_id is not None and str(row.institution_id) != str(student_institution_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error_code": "SHARED_SERVICE_NOT_AUTHORIZED"},
            )
        profile, section_name, admission_no, guardian_phone = None, None, None, None
        try:
            profile = (
                await session.execute(
                    select(StudentProfile).where(StudentProfile.user_id == student_id)
                )
            ).scalars().first()
            if profile is not None and profile.section_id:
                section_name = (
                    await session.execute(
                        select(Section.name).where(Section.id == profile.section_id)
                    )
                ).scalar_one_or_none()
            admission_no = (
                await session.execute(
                    select(Admission.admission_no).where(
                        Admission.student_id == student_id,
                        Admission.institution_id == row.institution_id,
                    ).order_by(Admission.created_at.desc()).limit(1)
                )
            ).scalar_one_or_none()
            guardian_phone = (
                await session.execute(
                    select(Admission.guardian_phone).where(
                        Admission.student_id == student_id,
                        Admission.institution_id == row.institution_id,
                        Admission.guardian_phone.is_not(None),
                    ).order_by(Admission.created_at.desc()).limit(1)
                )
            ).scalar_one_or_none()
        except SQLAlchemyError:
            pass
        return _student_projection(row, profile, section_name, admission_no, guardian_phone)


async def list_shared_students(
    provider_institution_id: str, service_domain: str,
    *, session_factory: Callable | None = None,
) -> list[dict[str, Any]]:
    """Read-only directory projection across provider + authorized consumers."""
    from app.models.admission import Admission
    from app.models.student_profile import StudentProfile
    from app.models.user import User

    async with shared_service_read_session(
        provider_institution_id, service_domain, session_factory=session_factory
    ) as (session, authorized_ids):
        rows = (
            await session.execute(
                select(User, StudentProfile)
                .outerjoin(StudentProfile, StudentProfile.user_id == User.id)
                .where(
                    User.institution_id.in_(authorized_ids),
                    User.role == "student",
                    User.is_active.is_(True),
                    User.deleted_at.is_(None),
                )
                .order_by(User.institution_id, User.id)
            )
        ).all()
        admissions = {
            a.student_id: a
            for a in (await session.execute(select(Admission).where(Admission.institution_id.in_(authorized_ids)))).scalars().all()
            if a.student_id
        }
        out = []
        for user, profile in rows:
            adm = admissions.get(user.id)
            out.append(_student_projection(user, profile, None, adm.admission_no if adm else None,
                                           adm.guardian_phone if adm else None))
        return out


__all__ = [
    "get_authorized_consumer_ids",
    "is_authorized_shared_consumer",
    "list_shared_students",
    "resolve_shared_student",
    "shared_service_read_session",
]
