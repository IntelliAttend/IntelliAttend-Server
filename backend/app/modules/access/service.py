"""Data-access and capability resolution for contextual roles."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import or_, select

from app.core.database import get_session_factory
from app.core.tenancy.capabilities import PERSONAS, resolve_capabilities
from app.core.tenancy.entitlements import effective_modules
from app.models.hostel import Hostel
from app.models.institution_module import InstitutionModule
from app.models.inventory import StockLocation
from app.models.role_capability import RoleCapability
from app.models.user import User
from app.models.user_role_assignment import UserRoleAssignment


def _validate(persona: str, hostel_id: str | None, stock_location_id: str | None) -> None:
    if persona not in PERSONAS:
        raise ValueError("INVALID_PERSONA")
    hostel_scoped = {"warden", "hostel_admin"}
    if persona in hostel_scoped and not hostel_id:
        raise ValueError("HOSTEL_REQUIRED")
    if persona in hostel_scoped and stock_location_id:
        raise ValueError("SCOPE_CONFLICT")
    if persona == "store_keeper" and not stock_location_id:
        raise ValueError("LOCATION_REQUIRED")
    if persona == "store_keeper" and hostel_id:
        raise ValueError("SCOPE_CONFLICT")
    if persona not in (hostel_scoped | {"store_keeper"}) and (hostel_id or stock_location_id):
        raise ValueError("SCOPE_NOT_ALLOWED")


class AccessService:
    @staticmethod
    async def list_hostels(institution_id: str) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(Hostel.id, Hostel.name, Hostel.code)
                    .where(Hostel.institution_id == institution_id, Hostel.is_active.is_(True))
                    .order_by(Hostel.name)
                )
            ).all()
            return [{"id": row[0], "name": row[1], "code": row[2]} for row in rows]

    @staticmethod
    async def list_stock_locations(institution_id: str) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(
                        StockLocation.id,
                        StockLocation.name,
                        StockLocation.code,
                        StockLocation.location_type,
                    )
                    .where(
                        StockLocation.institution_id == institution_id,
                        StockLocation.is_active.is_(True),
                    )
                    .order_by(StockLocation.name)
                )
            ).all()
            return [
                {"id": row[0], "name": row[1], "code": row[2], "location_type": row[3]}
                for row in rows
            ]

    @staticmethod
    async def list_assignable_users(institution_id: str, search: str | None = None) -> list[dict]:
        """Tenant users for the assignment form. Search is server-side: large tenants
        have thousands of users, so a fixed first page would hide the right person."""
        factory = get_session_factory()
        async with factory() as session:
            query = select(User.id, User.email, User.name, User.role).where(
                User.institution_id == institution_id, User.is_active.is_(True)
            )
            term = (search or "").strip()
            if term:
                pattern = f"%{term}%"
                query = query.where(or_(User.email.ilike(pattern), User.name.ilike(pattern)))
            rows = (await session.execute(query.order_by(User.email).limit(100))).all()
            return [
                {"id": row[0], "email": row[1], "name": row[2], "role": row[3]}
                for row in rows
            ]

    @staticmethod
    async def list_assignments(institution_id: str) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(UserRoleAssignment, User, Hostel, StockLocation)
                    .join(User, User.id == UserRoleAssignment.user_id)
                    .outerjoin(Hostel, Hostel.id == UserRoleAssignment.hostel_id)
                    .outerjoin(StockLocation, StockLocation.id == UserRoleAssignment.stock_location_id)
                    .where(UserRoleAssignment.institution_id == institution_id)
                    .order_by(User.email, UserRoleAssignment.created_at.desc())
                )
            ).all()
            return [
                {
                    "id": a.id,
                    "institution_id": a.institution_id,
                    "user_id": a.user_id,
                    "user_email": u.email,
                    "user_name": u.name,
                    "persona": a.persona,
                    "hostel_id": a.hostel_id,
                    "hostel_name": h.name if h else None,
                    "stock_location_id": a.stock_location_id,
                    "stock_location_name": sl.name if sl else None,
                    "is_active": a.is_active,
                    "granted_by": a.granted_by,
                    "created_at": a.created_at,
                }
                for a, u, h, sl in rows
            ]

    @staticmethod
    async def create_assignment(
        institution_id: str, data: dict, granted_by: str | None
    ) -> dict:
        persona = data["persona"]
        hostel_id = data.get("hostel_id")
        stock_location_id = data.get("stock_location_id")
        user_id = data["user_id"]
        _validate(persona, hostel_id, stock_location_id)

        factory = get_session_factory()
        async with factory() as session:
            user = (
                await session.execute(
                    select(User).where(User.id == user_id, User.institution_id == institution_id)
                )
            ).scalar_one_or_none()
            if user is None:
                raise ValueError("USER_NOT_FOUND")

            if hostel_id:
                hostel = (
                    await session.execute(
                        select(Hostel).where(Hostel.id == hostel_id, Hostel.institution_id == institution_id)
                    )
                ).scalar_one_or_none()
                if hostel is None:
                    raise ValueError("HOSTEL_NOT_FOUND")
            if stock_location_id:
                location = (
                    await session.execute(
                        select(StockLocation).where(
                            StockLocation.id == stock_location_id,
                            StockLocation.institution_id == institution_id,
                        )
                    )
                ).scalar_one_or_none()
                if location is None:
                    raise ValueError("LOCATION_NOT_FOUND")

            now = datetime.now(UTC)
            previous = (
                await session.execute(
                    select(UserRoleAssignment).where(
                        UserRoleAssignment.institution_id == institution_id,
                        UserRoleAssignment.user_id == user_id,
                        UserRoleAssignment.is_active.is_(True),
                    )
                )
            ).scalars().all()
            for row in previous:
                row.is_active = False
                row.updated_at = now

            assignment = UserRoleAssignment(
                id=str(uuid.uuid4()),
                institution_id=institution_id,
                user_id=user_id,
                persona=persona,
                hostel_id=hostel_id,
                stock_location_id=stock_location_id,
                is_active=True,
                granted_by=granted_by,
                created_at=now,
                updated_at=now,
            )
            session.add(assignment)
            await session.commit()
            return {
                "id": assignment.id,
                "user_id": user_id,
                "persona": persona,
                "hostel_id": hostel_id,
                "stock_location_id": stock_location_id,
                "is_active": True,
            }

    @staticmethod
    async def update_assignment(
        institution_id: str, assignment_id: str, data: dict
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            assignment = (
                await session.execute(
                    select(UserRoleAssignment).where(
                        UserRoleAssignment.id == assignment_id,
                        UserRoleAssignment.institution_id == institution_id,
                    )
                )
            ).scalar_one_or_none()
            if assignment is None:
                raise ValueError("ASSIGNMENT_NOT_FOUND")

            persona = data.get("persona", assignment.persona)
            hostel_id = data.get("hostel_id", assignment.hostel_id)
            stock_location_id = data.get("stock_location_id", assignment.stock_location_id)
            _validate(persona, hostel_id, stock_location_id)

            assignment.persona = persona
            assignment.hostel_id = hostel_id
            assignment.stock_location_id = stock_location_id
            assignment.updated_at = datetime.now(UTC)
            await session.commit()
            return {
                "id": assignment.id,
                "persona": persona,
                "hostel_id": hostel_id,
                "stock_location_id": stock_location_id,
                "is_active": assignment.is_active,
            }

    @staticmethod
    async def deactivate_assignment(institution_id: str, assignment_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            assignment = (
                await session.execute(
                    select(UserRoleAssignment).where(
                        UserRoleAssignment.id == assignment_id,
                        UserRoleAssignment.institution_id == institution_id,
                    )
                )
            ).scalar_one_or_none()
            if assignment is None:
                raise ValueError("ASSIGNMENT_NOT_FOUND")
            assignment.is_active = False
            assignment.updated_at = datetime.now(UTC)
            await session.commit()

    @staticmethod
    async def my_access(
        institution_id: str, user_id: str, fallback_persona: str | None = None
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            assignment = (
                await session.execute(
                    select(UserRoleAssignment).where(
                        UserRoleAssignment.institution_id == institution_id,
                        UserRoleAssignment.user_id == user_id,
                        UserRoleAssignment.is_active.is_(True),
                    )
                )
            ).scalar_one_or_none()

            module_rows = (
                await session.execute(
                    select(
                        InstitutionModule.module_code,
                        InstitutionModule.enabled,
                        InstitutionModule.expires_at,
                    ).where(InstitutionModule.institution_id == institution_id)
                )
            ).all()
            modules = effective_modules(
                [(code, bool(enabled), expires) for code, enabled, expires in module_rows],
                now=datetime.now(UTC),
            )

            # An active contextual assignment wins over the legacy users.role.
            # Users without one keep their old projection during rollout.
            persona = assignment.persona if assignment else fallback_persona
            if persona:
                overrides = {
                    row.capability: bool(row.allowed)
                    for row in (
                        await session.execute(
                            select(RoleCapability).where(
                                RoleCapability.institution_id == institution_id,
                                RoleCapability.persona == persona,
                            )
                        )
                    ).scalars().all()
                }
                capabilities = resolve_capabilities(
                    template="departmental",
                    persona=persona,
                    modules=modules,
                    overrides=overrides,
                )
            else:
                capabilities = frozenset()

            return {
                "tenant_id": institution_id,
                "user_id": user_id,
                "persona": persona,
                "hostel_id": assignment.hostel_id if assignment else None,
                "stock_location_id": assignment.stock_location_id if assignment else None,
                "modules": sorted(str(m) for m in modules),
                "capabilities": sorted(str(c) for c in capabilities),
            }
