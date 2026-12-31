"""Data-access and capability resolution for contextual roles."""

import asyncio
import uuid
from datetime import UTC, datetime

from firebase_admin import auth as firebase_auth
from sqlalchemy import or_, select

from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.tenancy.capabilities import PERSONAS, resolve_capabilities
from app.core.tenancy.context import tenant_scope
from app.core.tenancy.entitlements import effective_modules
from app.core.tenancy.lifecycle_gate import assert_tenant_live
from app.core.tenancy.versioning import bump_entitlement_version
from app.models.hostel import Hostel
from app.models.institution_module import InstitutionModule
from app.models.institution_role import InstitutionRole, InstitutionRolePermission, UserRole
from app.models.inventory import StockLocation
from app.models.role_capability import RoleCapability
from app.models.user import User
from app.models.user_role_assignment import UserRoleAssignment
from app.modules.platform.service import record_audit
from app.services.admin.board_admin_service import BoardAdminService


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
    async def _validate_campuses(
        session, institution_id: str, campus_ids: list[str] | None
    ) -> list[str]:
        from app.models.campus import Campus

        ids = list(dict.fromkeys(str(c).strip() for c in (campus_ids or []) if str(c).strip()))
        if not ids:
            return []
        rows = (
            await session.execute(
                select(Campus.id).where(
                    Campus.institution_id == institution_id,
                    Campus.id.in_(ids),
                    Campus.is_active.is_(True),
                )
            )
        ).scalars().all()
        if len(rows) != len(ids):
            raise ValueError("CAMPUS_NOT_FOUND")
        return ids

    @staticmethod
    async def _replace_user_campuses(
        session,
        institution_id: str,
        user_id: str,
        campus_ids: list[str],
        actor_id: str | None,
    ) -> None:
        from sqlalchemy import delete

        from app.models.user_campus import UserCampus

        await session.execute(
            delete(UserCampus).where(
                UserCampus.institution_id == institution_id,
                UserCampus.user_id == user_id,
            )
        )
        for idx, cid in enumerate(campus_ids):
            session.add(
                UserCampus(
                    user_id=user_id,
                    campus_id=cid,
                    institution_id=institution_id,
                    is_default=(idx == 0),
                    created_by=actor_id,
                )
            )

    @staticmethod
    async def list_user_campuses(institution_id: str, user_id: str) -> list[str]:
        from app.models.user_campus import UserCampus

        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(UserCampus.campus_id)
                    .where(
                        UserCampus.institution_id == institution_id,
                        UserCampus.user_id == user_id,
                    )
                    .order_by(UserCampus.is_default.desc(), UserCampus.campus_id)
                )
            ).scalars().all()
            return list(rows)

    @staticmethod
    async def set_user_campuses(
        institution_id: str, user_id: str, campus_ids: list[str], actor_id: str | None
    ) -> list[str]:
        factory = get_session_factory()
        async with factory() as session:
            user = (
                await session.execute(
                    select(User.id).where(User.id == user_id, User.institution_id == institution_id)
                )
            ).scalar_one_or_none()
            if user is None:
                raise ValueError("USER_NOT_FOUND")
            ids = await AccessService._validate_campuses(session, institution_id, campus_ids)
            await AccessService._replace_user_campuses(
                session, institution_id, user_id, ids, actor_id
            )
            await bump_entitlement_version(session, institution_id)
            await session.commit()
            return ids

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
                User.institution_id == institution_id, User.is_active.is_(True),
                User.role != "super_admin",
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
            from app.models.user_campus import UserCampus

            user_ids = {a.user_id for a, _, _, _ in rows}
            campus_map: dict[str, list[str]] = {}
            if user_ids:
                uc_rows = (
                    await session.execute(
                        select(UserCampus.user_id, UserCampus.campus_id)
                        .where(
                            UserCampus.institution_id == institution_id,
                            UserCampus.user_id.in_(user_ids),
                        )
                        .order_by(UserCampus.is_default.desc(), UserCampus.campus_id)
                    )
                ).all()
                for uid, cid in uc_rows:
                    campus_map.setdefault(uid, []).append(cid)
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
                    "campus_ids": campus_map.get(a.user_id, []),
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

            campus_ids = data.get("campus_ids")
            if campus_ids is not None:
                campus_ids = await AccessService._validate_campuses(
                    session, institution_id, campus_ids
                )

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
            if campus_ids is not None:
                await AccessService._replace_user_campuses(
                    session, institution_id, user_id, campus_ids, granted_by
                )
                await bump_entitlement_version(session, institution_id)
            await session.commit()
            return {
                "id": assignment.id,
                "user_id": user_id,
                "persona": persona,
                "hostel_id": hostel_id,
                "stock_location_id": stock_location_id,
                "campus_ids": campus_ids,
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
            if "campus_ids" in data and data.get("campus_ids") is not None:
                campus_ids = await AccessService._validate_campuses(
                    session, institution_id, data["campus_ids"]
                )
                await AccessService._replace_user_campuses(
                    session, institution_id, assignment.user_id, campus_ids, None
                )
                await bump_entitlement_version(session, institution_id)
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
            # Bump entitlement version for cache invalidation (live DB resolution
            # in authorize() immediately denies removed permissions). Do NOT set
            # permission_revoked_at here — that would force-logout every role
            # holder and lock out an admin editing their own role.
            await bump_entitlement_version(session, institution_id)
            await session.commit()

    @staticmethod
    async def my_access(
        institution_id: str, user_id: str, fallback_persona: str | None = None
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            # Institution roles (new model)
            from app.models.institution_role import (
                InstitutionRole,
                InstitutionRolePermission,
                UserCapabilityOverride,
            )
            from app.models.institution_role import UserRole as InstUserRole
            from app.models.role_capability_override import RoleCapabilityOverride

            inst_assignments = (
                await session.execute(
                    select(InstUserRole).where(
                        InstUserRole.institution_id == institution_id,
                        InstUserRole.user_id == user_id,
                    )
                )
            ).scalars().all()

            # Legacy persona assignment (fallback)
            legacy_assignment = (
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

            # UserCampus for scope
            from app.models.user_campus import UserCampus
            campus_rows = (
                await session.execute(
                    select(UserCampus.campus_id).where(
                        UserCampus.institution_id == institution_id,
                        UserCampus.user_id == user_id,
                    )
                )
            ).scalars().all()
            accessible_campuses = list(campus_rows)

            persona = None
            capabilities: set[str] = set()
            hostel_id = None
            stock_location_id = None

            if inst_assignments:
                # Institution roles exist — use them
                role_keys = {a.role_key for a in inst_assignments}
                definitions = {}
                from app.core.tenancy.access import _load_role_definitions
                definitions = await _load_role_definitions(session, institution_id, role_keys)

                granted_perms: set[str] = set()
                for a in inst_assignments:
                    defn = definitions.get(a.role_key)
                    if defn is None:
                        continue
                    for perm, allowed in defn["permissions"].items():
                        if allowed:
                            granted_perms.add(perm)
                    if a.scope_type == "hostel":
                        hostel_id = a.scope_id
                    if a.scope_type == "stock_location":
                        stock_location_id = a.scope_id

                # Auto-derive capabilities from granted permissions
                from app.core.tenancy.capabilities import PERMISSION_TO_CAPABILITIES
                for perm in granted_perms:
                    capabilities.update(PERMISSION_TO_CAPABILITIES.get(perm, []))

                # Apply capability overrides (RoleCapabilityOverride)
                override_rows = (
                    await session.execute(
                        select(RoleCapabilityOverride).where(
                            RoleCapabilityOverride.institution_id == institution_id,
                            RoleCapabilityOverride.role_key.in_(role_keys),
                        )
                    )
                ).scalars().all()
                for o in override_rows:
                    if not o.allowed:
                        capabilities.discard(o.capability)

                # User-level capability overrides
                user_override_rows = (
                    await session.execute(
                        select(UserCapabilityOverride).where(
                            UserCapabilityOverride.institution_id == institution_id,
                            UserCapabilityOverride.user_id == user_id,
                        )
                    )
                ).scalars().all()
                for o in user_override_rows:
                    if o.allowed:
                        capabilities.add(o.permission)
                    else:
                        capabilities.discard(o.permission)

                # persona = first role key (for backward compat)
                persona = inst_assignments[0].role_key if inst_assignments else fallback_persona
                hostel_id = hostel_id or (legacy_assignment.hostel_id if legacy_assignment else None)
                stock_location_id = stock_location_id or (legacy_assignment.stock_location_id if legacy_assignment else None)
            elif legacy_assignment:
                # Legacy persona fallback
                persona = legacy_assignment.persona
                hostel_id = legacy_assignment.hostel_id
                stock_location_id = legacy_assignment.stock_location_id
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
                persona = fallback_persona

            user_row = (await session.execute(select(User).where(User.id == user_id, User.institution_id == institution_id))).scalar_one_or_none()
            first_login_completed = bool(getattr(user_row, "first_login_completed", True)) if user_row is not None else True

            return {
                "tenant_id": institution_id,
                "user_id": user_id,
                "persona": persona,
                "hostel_id": hostel_id,
                "stock_location_id": stock_location_id,
                "accessible_campuses": accessible_campuses,
                "modules": sorted(str(m) for m in modules),
                "capabilities": sorted(str(c) for c in capabilities),
                "first_login_completed": first_login_completed,
                "must_change_password": not first_login_completed,
            }

    # users.role has a legacy CHECK constraint; the real authority comes from
    # UserRole + InstitutionRolePermission with use_static_floor=False.
    PROVISION_LEGACY_ROLE = "staff"

    @staticmethod
    async def provision_staff_credentials(
        institution_id: str, data: dict, *, actor_id: str | None
    ) -> dict:
        """Create a least-privilege institutional login (Firebase + User + UserRole)."""
        role_key = (data.get("role_key") or "admission_clerk").strip()
        email = (data.get("email") or "").strip().lower()
        name = (data.get("name") or "").strip()
        if not email or "@" not in email or not name:
            raise ValueError("INVALID_CREDENTIALS")
        await assert_tenant_live(institution_id)

        from app.modules.platform import roles_service

        factory = get_session_factory()
        with tenant_scope(institution_id, role="admin", status="active"):
          async with factory() as session:
            # Tenant-scoped email collision.
            if (
                await session.execute(
                    select(User.id).where(User.email == email, User.institution_id == institution_id)
                )
            ).scalar_one_or_none():
                raise ValueError("EMAIL_EXISTS")

            # Role must exist and be active.
            role_def = (await session.execute(select(InstitutionRole).where(InstitutionRole.institution_id == institution_id, InstitutionRole.role_key == role_key))).scalar_one_or_none()
            if role_def is None:
                raise ValueError("ROLE_NOT_FOUND")
            if not role_def.is_active:
                raise ValueError("ROLE_INACTIVE")
            if role_key == "super_admin":
                raise ValueError("SUPER_ADMIN_NOT_ALLOWED")
            if getattr(role_def, "scope_class", None) == "platform":
                raise ValueError("SUPER_ADMIN_NOT_ALLOWED")

            campus_ids = await AccessService._validate_campuses(
                session, institution_id, data.get("campus_ids")
            )
            from app.core.tenancy.campus_scope import ALL_CAMPUS_ROLES
            if role_key not in ALL_CAMPUS_ROLES and role_def.scope_class != "institution" and not campus_ids:
                raise ValueError("CAMPUS_REQUIRED")

            role_perms = {
                r.permission: r.allowed
                for r in (await session.execute(
                    select(InstitutionRolePermission).where(
                        InstitutionRolePermission.institution_id == institution_id,
                        InstitutionRolePermission.role_key == role_key,
                    )
                )).scalars().all()
            }

            # Module ceiling: disabled-module grants cannot be provisioned or
            # used for escalation on a partially-entitled tenant.
            from datetime import UTC, datetime

            from app.core.tenancy.access import module_ceiling
            from app.core.tenancy.entitlements import effective_modules
            from app.models.institution_module import InstitutionModule
            module_rows = (
                await session.execute(
                    select(
                        InstitutionModule.module_code,
                        InstitutionModule.enabled,
                        InstitutionModule.expires_at,
                    ).where(InstitutionModule.institution_id == institution_id)
                )
            ).all()
            ceiling = module_ceiling(frozenset(str(m) for m in effective_modules(module_rows, now=datetime.now(UTC))))
            role_perms = {k: v for k, v in role_perms.items() if k in ceiling}

            # Two-Door Anti-Escalation.
            if actor_id is not None:
                actor_perms, actor_max_rank, actor_scope = await roles_service._resolve_actor_context(
                    session, institution_id, actor_id
                )
            else:
                actor_perms, actor_max_rank, actor_scope = frozenset(p.value for p in Permission), 100, None
            roles_service._check_anti_escalation(
                actor_perms=actor_perms,
                actor_max_rank=actor_max_rank,
                actor_scope=actor_scope,
                granted_permissions=role_perms,
                target_rank=role_def.rank,
                target_scope_class=role_def.scope_class,
            )

            # High-privilege confirmation.
            is_high_privilege = bool(role_perms.get("role:manage", False) or role_perms.get("access:assign", False))
            if is_high_privilege and not data.get("confirm_high_privilege"):
                raise ValueError("CONFIRMATION_REQUIRED")

            temp_password = BoardAdminService._generate_temp_password()
            try:
                fb_user = await asyncio.to_thread(
                    firebase_auth.create_user,
                    email=email, password=temp_password, display_name=name,
                )
            except firebase_auth.EmailAlreadyExistsError as exc:
                raise ValueError("EMAIL_EXISTS") from exc
            if not await asyncio.to_thread(
                BoardAdminService._verify_firebase_credentials, email, temp_password
            ):
                await asyncio.to_thread(firebase_auth.delete_user, fb_user.uid)
                raise ValueError("CREDENTIAL_VERIFICATION_FAILED")

            user_id = f"usr_{uuid.uuid4().hex[:16]}"
            try:
                session.add(User(
                    id=user_id, institution_id=institution_id, email=email,
                    name=name, role=AccessService.PROVISION_LEGACY_ROLE,
                    firebase_uid=fb_user.uid, auth_status="active", is_active=True,
                    first_login_completed=False,
                ))
                session.add(UserRole(
                    id=f"ur_{uuid.uuid4().hex[:20]}", institution_id=institution_id,
                    user_id=user_id, role_key=role_key, granted_by=actor_id,
                ))
                await AccessService._replace_user_campuses(
                    session, institution_id, user_id, campus_ids, actor_id
                )
                await record_audit(
                    session, actor_id=actor_id, actor_email=None,
                    institution_id=institution_id, action="STAFF_PROVISIONED",
                    detail={"user_id": user_id, "email": email, "role_key": role_key},
                )
                await bump_entitlement_version(session, institution_id)
                await session.commit()
            except Exception:
                await session.rollback()
                await asyncio.to_thread(firebase_auth.delete_user, fb_user.uid)
                raise

        return {
            "user_id": user_id,
            "email": email,
            "role_key": role_key,
            "temp_password": temp_password,
            "campus_ids": campus_ids,
        }
