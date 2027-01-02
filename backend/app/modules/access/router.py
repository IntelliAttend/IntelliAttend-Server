import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select, text

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.tenancy.versioning import bump_entitlement_version
from app.models.institution_module import InstitutionModule
from app.models.institution_role import InstitutionRole, InstitutionRolePermission
from app.models.platform_audit import PlatformAuditEvent
from app.models.user import User
from app.modules.access import schemas
from app.modules.access.dependencies import LEGACY_PERSONA
from app.modules.access.invitations_service import InvitationsService
from app.modules.access.service import AccessService
from app.modules.platform import roles_service
from app.modules.platform.service import record_audit

router = APIRouter(prefix="/api/v1/access", tags=["Contextual Access"])


def _tenant(ctx: AuthContext) -> str:
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_REQUIRED"})
    return ctx.institution_id


@router.get("/users", response_model=list[schemas.AssignableUser])
async def list_assignable_users(
    search: str | None = Query(default=None, alias="q"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_VIEW])),
):
    users = await AccessService.list_assignable_users(_tenant(ctx), search)
    return users[offset:offset + limit]


@router.get("/hostels", response_model=list[schemas.ScopeOption])
async def list_hostels(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_VIEW])),
):
    return await AccessService.list_hostels(_tenant(ctx))


@router.get("/stock-locations", response_model=list[schemas.ScopeOption])
async def list_stock_locations(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_VIEW])),
):
    return await AccessService.list_stock_locations(_tenant(ctx))


@router.get("/role-assignments", response_model=list[schemas.RoleAssignmentResponse])
async def list_role_assignments(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_VIEW])),
):
    assignments = await AccessService.list_assignments(_tenant(ctx))
    return assignments[offset:offset + limit]


@router.get("/assignments")
async def list_access_assignments(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCESS_ASSIGN])),
):
    tid = _tenant(ctx)
    factory = get_session_factory()
    async with factory() as session:
        from app.models.institution_role import UserRole
        from app.models.user import User
        from app.models.user_campus import UserCampus
        rows = (await session.execute(
            select(UserRole, User).join(User, User.id == UserRole.user_id)
            .where(UserRole.institution_id == tid, UserRole.role_key != "super_admin", User.role != "super_admin")
            .order_by(User.email, UserRole.granted_at.desc())
            .limit(limit).offset(offset)
        )).all()
        user_ids = {r[0].user_id for r in rows}
        campus_map = {}
        if user_ids:
            uc_rows = (await session.execute(
                select(UserCampus.user_id, UserCampus.campus_id).where(
                    UserCampus.institution_id == tid,
                    UserCampus.user_id.in_(user_ids),
                )
            )).all()
            for uid, cid in uc_rows:
                campus_map.setdefault(uid, []).append(cid)
        return [
            {
                "id": ur.id,
                "institution_id": ur.institution_id,
                "user_id": ur.user_id,
                "user_email": u.email,
                "user_name": u.name,
                "role_key": ur.role_key,
                "scope_type": ur.scope_type,
                "scope_id": ur.scope_id,
                "campus_ids": campus_map.get(ur.user_id, []),
                "is_active": True,
                "granted_by": ur.granted_by,
                "created_at": ur.granted_at.isoformat() if ur.granted_at else None,
            }
            for ur, u in rows
        ]


@router.post("/role-assignments", status_code=status.HTTP_201_CREATED)
async def create_role_assignment(
    body: schemas.CreateRoleAssignmentRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_UPDATE])),
):
    try:
        result = await AccessService.create_assignment(
            _tenant(ctx), body.model_dump(), granted_by=ctx.user_id
        )
        return {"success": True, **result}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/role-assignments/{assignment_id}")
async def update_role_assignment(
    assignment_id: str,
    body: schemas.UpdateRoleAssignmentRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_UPDATE])),
):
    try:
        result = await AccessService.update_assignment(
            _tenant(ctx), assignment_id, body.model_dump(exclude_none=True)
        )
        return {"success": True, **result}
    except ValueError as exc:
        code = 404 if str(exc) == "ASSIGNMENT_NOT_FOUND" else 400
        raise HTTPException(status_code=code, detail=str(exc)) from exc


@router.delete("/role-assignments/{assignment_id}")
async def deactivate_role_assignment(
    assignment_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_UPDATE])),
):
    try:
        await AccessService.deactivate_assignment(_tenant(ctx), assignment_id)
        return {"success": True, "message": "Role assignment deactivated"}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/assignments", status_code=status.HTTP_201_CREATED)
async def create_access_assignment(
    body: schemas.CreateAccessAssignmentRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCESS_ASSIGN])),
):
    if body.role_key == "super_admin":
        raise HTTPException(status_code=403, detail={"error_code": "SUPER_ADMIN_NOT_ALLOWED"})
    tid = _tenant(ctx)
    factory = get_session_factory()
    async with factory() as session:
        from app.models.user import User
        target = (await session.execute(select(User).where(User.id == body.user_id, User.institution_id == tid))).scalar_one_or_none()
        if target is None or target.role == "super_admin":
            raise HTTPException(status_code=404, detail={"error_code": "USER_NOT_FOUND"})
        result = await roles_service.assign_role(
            session, institution_id=tid,
            user_id=body.user_id,
            role_key=body.role_key,
            scope_type=body.scope_type,
            scope_id=body.scope_id,
            actor_id=ctx.user_id,
            actor_email=ctx.email,
        )
        # Update campus assignments if provided
        if body.campus_ids:
            from app.modules.access.service import AccessService
            await AccessService._replace_user_campuses(
                session, tid, body.user_id, body.campus_ids, ctx.user_id
            )
            await bump_entitlement_version(session, tid)
        await session.commit()
        return {"success": True, **result}


@router.delete("/assignments/{assignment_id}")
async def deactivate_access_assignment(
    assignment_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCESS_ASSIGN])),
):
    tid = _tenant(ctx)
    factory = get_session_factory()
    async with factory() as session:
        # Look up the assignment to get user_id and role_key
        from app.models.institution_role import UserRole
        assignment = (await session.execute(select(UserRole).where(UserRole.id == assignment_id, UserRole.institution_id == tid))).scalar_one_or_none()
        if assignment is None:
            raise HTTPException(status_code=404, detail={"error_code": "ASSIGNMENT_NOT_FOUND"})
        await roles_service.unassign_role(
            session, institution_id=tid,
            user_id=assignment.user_id,
            role_key=assignment.role_key,
            actor_id=ctx.user_id,
            actor_email=ctx.email,
        )
        return {"success": True, "message": "Role assignment deactivated"}


@router.post("/staff-credentials", status_code=status.HTTP_201_CREATED, response_model=schemas.ProvisionStaffResponse)
async def provision_staff_credentials(
    body: schemas.ProvisionStaffRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_UPDATE])),
):
    try:
        return await AccessService.provision_staff_credentials(
            _tenant(ctx), body.model_dump(), actor_id=ctx.user_id
        )
    except ValueError as exc:
        if str(exc) in ("EMAIL_EXISTS", "CONFIRMATION_REQUIRED", "HIGH_PRIVILEGE_CONFIRMATION_REQUIRED"):
            code = status.HTTP_409_CONFLICT
        elif str(exc) == "ROLE_NOT_FOUND":
            code = status.HTTP_404_NOT_FOUND
        elif str(exc) in ("SUPER_ADMIN_NOT_ALLOWED", "INSUFFICIENT_PRIVILEGES"):
            code = status.HTTP_403_FORBIDDEN
        else:
            code = status.HTTP_400_BAD_REQUEST
        raise HTTPException(status_code=code, detail=str(exc)) from exc


@router.get("/users/{user_id}/campuses", response_model=list[str])
async def get_user_campuses(
    user_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_VIEW])),
):
    return await AccessService.list_user_campuses(_tenant(ctx), user_id)


@router.put("/users/{user_id}/campuses")
async def set_user_campuses(
    user_id: str,
    body: schemas.UserCampusesRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_UPDATE])),
):
    try:
        campus_ids = await AccessService.set_user_campuses(
            _tenant(ctx), user_id, body.campus_ids, actor_id=ctx.user_id
        )
    except ValueError as exc:
        code = 404 if str(exc) == "USER_NOT_FOUND" else 400
        raise HTTPException(status_code=code, detail=str(exc)) from exc
    return {"user_id": user_id, "campus_ids": campus_ids}


# ── Tenant-axis role management (Phase 1A) ──────────────────────────────

@router.get("/roles")
async def list_access_roles(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ROLE_MANAGE])),
):
    tid = _tenant(ctx)
    factory = get_session_factory()
    async with factory() as session:
        roles = await roles_service.list_roles(session, tid)
        roles = [r for r in roles if r.get("role_key") != "super_admin" and r.get("scope_class") != "platform"]
        return roles[offset:offset + limit]


@router.post("/roles", status_code=status.HTTP_201_CREATED)
async def create_access_role(
    body: schemas.SaveRoleRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ROLE_MANAGE])),
):
    if body.role_key == "super_admin" or body.scope_class == "platform":
        raise HTTPException(status_code=403, detail={"error_code": "SUPER_ADMIN_NOT_ALLOWED"})
    tid = _tenant(ctx)
    factory = get_session_factory()
    async with factory() as session:
        result = await roles_service.save_role(
            session, institution_id=tid,
            role_key=body.role_key,
            name=body.name,
            description=body.description,
            axis=body.axis,
            scope_class=body.scope_class,
            rank=body.rank,
            use_static_floor=body.use_static_floor,
            permissions=body.permissions,
            actor_id=ctx.user_id,
            actor_email=ctx.email,
        )
        return result


@router.put("/roles/{role_key}")
async def update_access_role(
    role_key: str,
    body: schemas.SaveRoleRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ROLE_MANAGE])),
):
    if role_key == "super_admin":
        raise HTTPException(status_code=403, detail={"error_code": "SUPER_ADMIN_NOT_ALLOWED"})
    tid = _tenant(ctx)
    factory = get_session_factory()
    async with factory() as session:
        # block platform roles
        from app.models.institution_role import InstitutionRole as _Role
        existing = (await session.execute(select(_Role).where(_Role.institution_id == tid, _Role.role_key == role_key))).scalar_one_or_none()
        if existing is not None and (existing.scope_class == "platform"):
            raise HTTPException(status_code=403, detail={"error_code": "SUPER_ADMIN_NOT_ALLOWED"})
        if body.scope_class == "platform":
            raise HTTPException(status_code=403, detail={"error_code": "SUPER_ADMIN_NOT_ALLOWED"})
        result = await roles_service.save_role(
            session, institution_id=tid,
            role_key=role_key,
            name=body.name,
            description=body.description,
            axis=body.axis,
            scope_class=body.scope_class,
            rank=body.rank,
            use_static_floor=body.use_static_floor,
            permissions=body.permissions,
            actor_id=ctx.user_id,
            actor_email=ctx.email,
        )
        return result


@router.delete("/roles/{role_key}")
async def delete_access_role(
    role_key: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ROLE_MANAGE])),
):
    if role_key == "super_admin":
        raise HTTPException(status_code=403, detail={"error_code": "SUPER_ADMIN_NOT_ALLOWED"})
    tid = _tenant(ctx)
    factory = get_session_factory()
    async with factory() as session:
        from app.models.institution_role import InstitutionRole
        existing = (await session.execute(select(InstitutionRole).where(InstitutionRole.institution_id == tid, InstitutionRole.role_key == role_key))).scalar_one_or_none()
        if existing is not None and existing.scope_class == "platform":
            raise HTTPException(status_code=403, detail={"error_code": "SUPER_ADMIN_NOT_ALLOWED"})
        result = await roles_service.delete_role(
            session, institution_id=tid, role_key=role_key,
            actor_id=ctx.user_id, actor_email=ctx.email,
        )
        return result


@router.post("/roles/{role_key}/clone")
async def clone_access_role(
    role_key: str,
    body: schemas.CloneRoleRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ROLE_MANAGE])),
):
    tid = _tenant(ctx)
    factory = get_session_factory()
    async with factory() as session:
        # Load source role
        source = (await session.execute(select(InstitutionRole).where(InstitutionRole.institution_id == tid, InstitutionRole.role_key == role_key))).scalar_one_or_none()
        if source is None:
            raise HTTPException(status_code=404, detail={"error_code": "ROLE_NOT_FOUND"})
        if role_key == "super_admin" or source.scope_class == "platform":
            raise HTTPException(status_code=403, detail={"error_code": "SUPER_ADMIN_NOT_ALLOWED"})
        new_key = body.new_role_key
        if not new_key:
            raise HTTPException(status_code=400, detail={"error_code": "NEW_KEY_REQUIRED"})
        # Anti-escalation: actor must hold all source permissions
        actor_perms, actor_max_rank, actor_scope = await roles_service._resolve_actor_context(
            session, tid, ctx.user_id
        )
        source_perms = {
            r.permission: r.allowed
            for r in (await session.execute(
                select(InstitutionRolePermission).where(
                    InstitutionRolePermission.institution_id == tid,
                    InstitutionRolePermission.role_key == role_key,
                )
            )).scalars().all()
        }
        roles_service._check_anti_escalation(
            actor_perms=actor_perms,
            actor_max_rank=actor_max_rank,
            actor_scope=actor_scope,
            granted_permissions=source_perms,
            target_rank=source.rank,
            target_scope_class=source.scope_class,
        )
        # Create new role with source permissions
        result = await roles_service.save_role(
            session, institution_id=tid,
            role_key=new_key,
            name=body.new_name or source.name + " (copy)",
            description=source.description,
            axis=source.axis,
            scope_class=source.scope_class,
            rank=source.rank,
            use_static_floor=False,
            permissions=source_perms,
            actor_id=ctx.user_id,
            actor_email=ctx.email,
        )
        await record_audit(
            session, actor_id=ctx.user_id, actor_email=ctx.email,
            institution_id=tid, action="ROLE_CLONED",
            detail={"source": role_key, "target": new_key},
        )
        await session.commit()
        return result


@router.post("/roles/{role_key}/reset-default")
async def reset_access_role_default(
    role_key: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ROLE_MANAGE])),
):
    tid = _tenant(ctx)
    factory = get_session_factory()
    async with factory() as session:
        from app.core.rbac.system_roles import SYSTEM_ROLES
        if role_key == "super_admin":
            raise HTTPException(status_code=403, detail={"error_code": "SUPER_ADMIN_NOT_ALLOWED"})
        source = next((r for r in SYSTEM_ROLES if r.key == role_key), None)
        if source is None:
            raise HTTPException(status_code=404, detail={"error_code": "NOT_SYSTEM_ROLE"})
        perms = {p.value: True for p in source.permissions}
        result = await roles_service.save_role(
            session, institution_id=tid,
            role_key=role_key,
            name=source.name,
            description=source.description,
            axis=source.axis if hasattr(source, "axis") else None,
            scope_class=str(source.scope_class),
            rank=source.rank,
            use_static_floor=False,
            permissions=perms,
            actor_id=ctx.user_id,
            actor_email=ctx.email,
        )
        await record_audit(
            session, actor_id=ctx.user_id, actor_email=ctx.email,
            institution_id=tid, action="ROLE_RESET_TO_DEFAULT",
            detail={"role_key": role_key},
        )
        await session.commit()
        return result


@router.put("/roles/{role_key}/capabilities")
async def update_access_role_capabilities(
    role_key: str,
    body: schemas.SaveRoleCapabilitiesRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ROLE_MANAGE])),
):
    if role_key == "super_admin":
        raise HTTPException(status_code=403, detail={"error_code": "SUPER_ADMIN_NOT_ALLOWED"})
    tid = _tenant(ctx)
    factory = get_session_factory()
    async with factory() as session:
        from app.models.institution_role import InstitutionRole
        existing = (await session.execute(select(InstitutionRole).where(InstitutionRole.institution_id == tid, InstitutionRole.role_key == role_key))).scalar_one_or_none()
        if existing is not None and existing.scope_class == "platform":
            raise HTTPException(status_code=403, detail={"error_code": "SUPER_ADMIN_NOT_ALLOWED"})
        result = await roles_service.save_role_capabilities(
            session, institution_id=tid,
            role_key=role_key,
            capabilities=body.capabilities,
            actor_id=ctx.user_id,
            actor_email=ctx.email,
        )
        return result


@router.get("/permission-catalog", response_model=schemas.PermissionCatalogResponse)
async def get_permission_catalog(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ROLE_MANAGE])),
):
    tid = _tenant(ctx)
    from datetime import UTC, datetime

    from app.core.rbac.permissions import (
        PERMISSION_ACTION_MAP,
        PERMISSION_MODULE,
        PERMISSION_SCOPE,
        Permission,
    )
    from app.core.tenancy.capabilities import PERMISSION_TO_CAPABILITIES
    from app.core.tenancy.entitlements import effective_modules

    factory = get_session_factory()
    async with factory() as session:
        module_rows = (await session.execute(
            select(
                InstitutionModule.module_code,
                InstitutionModule.enabled,
                InstitutionModule.expires_at,
            ).where(InstitutionModule.institution_id == tid)
        )).all()
    modules = effective_modules(
        [(code, bool(enabled), expires) for code, enabled, expires in module_rows],
        now=datetime.now(UTC),
    )
    bought = {str(m) for m in modules}

    standard_actions = ["view", "create", "update", "delete", "approve", "print", "export", "forward"]

    # Group tenant permissions by module.
    by_module: dict[str, list[Permission]] = {}
    for perm in Permission:
        if PERMISSION_SCOPE.get(perm) != "tenant":
            continue
        module = PERMISSION_MODULE.get(perm)
        if module not in bought:
            continue
        by_module.setdefault(module, []).append(perm)

    module_sections = []
    for module_key in sorted(by_module.keys()):
        perms = by_module[module_key]
        matrix: dict[str, list] = {}
        domain_actions: list = []
        for perm in sorted(perms, key=lambda p: p.value):
            action = PERMISSION_ACTION_MAP[perm][1]
            item = schemas.PermissionCatalogItem(
                permission=perm.value,
                module=module_key,
                action=action,
                label=perm.value,
                capabilities=sorted(PERMISSION_TO_CAPABILITIES.get(perm.value, [])),
                grantable_by_actor=(perm.value in (ctx.permissions or [])),
            )
            if action in standard_actions:
                matrix.setdefault(action, []).append(item)
            else:
                domain_actions.append(item)
        # Ensure all standard actions present as keys only if non-empty? Keep mapping of action->list (empty omitted by spec? spec says mapping; keep present with empty list for UI stability)
        for a in standard_actions:
            matrix.setdefault(a, [])
        # Remove empty standard action buckets to match "matrix mapping" cleanliness? Keep all for UI. We'll keep non-empty only to avoid noise? Spec: mapping of standard action -> metadata. Keep all present.
        module_sections.append(schemas.PermissionCatalogModule(
            module_key=module_key,
            label=module_key,
            matrix=matrix,
            domain_actions=domain_actions,
        ))

    return schemas.PermissionCatalogResponse(
        standard_actions=standard_actions,
        modules=module_sections,
    )


@router.get("/effective-access")
async def get_effective_access(
    user_id: str = Query(...),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCESS_ASSIGN])),
):
    tid = _tenant(ctx)
    factory = get_session_factory()
    async with factory() as session:
        from app.models.user import User
        target = (await session.execute(select(User).where(User.id == user_id, User.institution_id == tid))).scalar_one_or_none()
        if target is None or target.role == "super_admin":
            raise HTTPException(status_code=404, detail={"error_code": "USER_NOT_FOUND"})
        from app.core.tenancy.access import resolve_access
        from app.core.tenancy.context import get_tenant_context
        tc = get_tenant_context()
        modules = tc.modules if tc else frozenset()
        access = await resolve_access(
            user_id=user_id,
            role=ctx.role,
            institution_id=tid,
            modules=modules,
            session=session,
        )
        return {
            "user_id": user_id,
            "permissions": sorted(access.permissions),
            "roles": [r.role_key for r in access.roles],
            "from_static_map": access.from_static_map,
            "evidence": access.evidence,
            "permission_scopes": {
                perm: [{"scope_type": sc.scope_type, "scope_id": sc.scope_id} for sc in scopes]
                for perm, scopes in access.permission_scopes.items()
            },
        }


@router.get("/audit-log")
async def get_access_audit_log(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ROLE_MANAGE])),
):
    tid = _tenant(ctx)
    factory = get_session_factory()
    async with factory() as session:
        from sqlalchemy import select

        from app.models.platform_audit import PlatformAuditEvent
        ALLOWED_ACTIONS = {
            "ROLE_DEFINITION_SAVED", "ROLE_DEFINITION_DELETED",
            "ROLE_CAPABILITIES_SAVED", "ROLE_ASSIGNED", "ROLE_UNASSIGNED",
            "ROLE_CLONED", "ROLE_RESET_TO_DEFAULT",
            "STAFF_PROVISIONED", "STAFF_REVOKED", "STAFF_PASSWORD_RESET",
            "STAFF_INVITED", "STAFF_INVITATION_REVOKED", "STAFF_INVITATION_ACCEPTED",
            "USER_CAMPUS_UPDATED",
            "ROLE_CREATED", "ROLE_UPDATED", "ROLE_DELETED",
            "ROLE_PERMISSIONS_CHANGED", "ROLE_CAPABILITIES_CHANGED",
            "USER_ROLE_ASSIGNED", "USER_ROLE_REVOKED",
        }
        rows = (await session.execute(
            select(PlatformAuditEvent).where(
                PlatformAuditEvent.institution_id == tid,
                PlatformAuditEvent.action.in_(ALLOWED_ACTIONS),
            ).order_by(PlatformAuditEvent.created_at.desc()).limit(limit).offset(offset)
        )).scalars().all()
        return [
            {
                "id": r.id,
                "actor_id": r.actor_id,
                "actor_email": r.actor_email,
                "action": r.action,
                "detail": r.detail,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]


@router.post("/users/{user_id}/deactivate")
async def deactivate_access_user(
    user_id: str,
    body: schemas.DeactivateUserRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_MANAGE])),
):
    tid = _tenant(ctx)
    factory = get_session_factory()
    async with factory() as session:
        from datetime import UTC, datetime

        from app.models.user import User
        user = (await session.execute(select(User).where(User.id == user_id, User.institution_id == tid))).scalar_one_or_none()
        if user is None:
            raise HTTPException(status_code=404, detail={"error_code": "USER_NOT_FOUND"})
        user.is_active = False
        user.permission_revoked_at = datetime.now(UTC)
        await record_audit(
            session, actor_id=ctx.user_id, actor_email=ctx.email,
            institution_id=tid, action="STAFF_REVOKED",
            detail={"user_id": user_id, "email": user.email},
        )
        await bump_entitlement_version(session, tid)
        await session.commit()
        return {"user_id": user_id, "deactivated": True}


@router.post("/users/{user_id}/reset-password")
async def reset_access_user_password(
    user_id: str,
    body: schemas.ResetPasswordRequest = schemas.ResetPasswordRequest(),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_MANAGE])),
):
    tid = _tenant(ctx)
    factory = get_session_factory()
    async with factory() as session:
        from firebase_admin import auth as firebase_auth

        from app.models.user import User
        from app.services.admin.board_admin_service import BoardAdminService

        user = (await session.execute(select(User).where(User.id == user_id, User.institution_id == tid))).scalar_one_or_none()
        if user is None or not user.firebase_uid:
            raise HTTPException(status_code=404, detail={"error_code": "USER_NOT_FOUND"})

        # Cross-tenant firebase_uid check
        from sqlalchemy import func
        count = (await session.execute(
            select(func.count_users_by_firebase_uid(user.firebase_uid))
        )).scalar()
        if count and count > 1:
            raise HTTPException(status_code=409, detail={"error_code": "SHARED_ACCOUNT"})

        password = BoardAdminService._generate_temp_password()
        await asyncio.to_thread(firebase_auth.update_user, user.firebase_uid, password=password)
        if not await asyncio.to_thread(BoardAdminService._verify_firebase_credentials, user.email, password):
            raise HTTPException(status_code=502, detail={"error_code": "CREDENTIAL_VERIFICATION_FAILED"})

        user.first_login_completed = False
        await bump_entitlement_version(session, tid)

        await record_audit(
            session, actor_id=ctx.user_id, actor_email=ctx.email,
            institution_id=tid, action="STAFF_PASSWORD_RESET",
            detail={"user_id": user_id, "email": user.email},
        )
        await session.commit()
        return {"user_id": user_id, "email": user.email, "temporary_password": password}



@router.put("/users/{user_id}/capability-overrides")
async def set_user_capability_overrides(
    user_id: str,
    body: dict,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCESS_ASSIGN])),
):
    tid = _tenant(ctx)
    factory = get_session_factory()
    async with factory() as session:
        from app.models.institution_role import UserCapabilityOverride
        from app.models.user import User

        user = (await session.execute(select(User).where(User.id == user_id, User.institution_id == tid))).scalar_one_or_none()
        if user is None:
            raise HTTPException(status_code=404, detail={"error_code": "USER_NOT_FOUND"})

        overrides = body.get("overrides", {}) if isinstance(body, dict) else {}
        for perm, allowed in overrides.items():
            existing = (await session.execute(
                select(UserCapabilityOverride).where(
                    UserCapabilityOverride.user_id == user_id,
                    UserCapabilityOverride.institution_id == tid,
                    UserCapabilityOverride.permission == perm,
                )
            )).scalar_one_or_none()
            if existing is not None:
                existing.allowed = bool(allowed)
                existing.updated_by = ctx.user_id
            else:
                session.add(UserCapabilityOverride(
                    user_id=user_id,
                    institution_id=tid,
                    permission=perm,
                    allowed=bool(allowed),
                    updated_by=ctx.user_id,
                ))
        await bump_entitlement_version(session, tid)
        await record_audit(
            session, actor_id=ctx.user_id, actor_email=ctx.email,
            institution_id=tid, action="USER_CAPABILITY_OVERRIDE",
            detail={"user_id": user_id, "overrides": overrides},
        )
        await session.commit()
        return {"user_id": user_id, "overrides": overrides}


# ── Staff invitations (Phase 5) ─────────────────────────────────────────

@router.post("/invitations", status_code=status.HTTP_201_CREATED)
async def create_invitation(
    body: schemas.CreateInvitationRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_MANAGE, Permission.ACCESS_ASSIGN])),
):
    tid = _tenant(ctx)
    factory = get_session_factory()
    async with factory() as session:
        try:
            result = await InvitationsService.create_invitation(
                session, tid, body.model_dump(), ctx.user_id
            )
        except ValueError as exc:
            code = status.HTTP_409_CONFLICT if str(exc) == "CONFIRMATION_REQUIRED" else (
                status.HTTP_404_NOT_FOUND if str(exc) == "ROLE_NOT_FOUND" else status.HTTP_400_BAD_REQUEST
            )
            raise HTTPException(status_code=code, detail=str(exc)) from exc
        return result


@router.get("/invitations")
async def list_invitations(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_MANAGE])),
):
    tid = _tenant(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await InvitationsService.list_invitations(session, tid, limit, offset)


@router.delete("/invitations/{invitation_id}")
async def revoke_invitation(
    invitation_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_MANAGE])),
):
    tid = _tenant(ctx)
    factory = get_session_factory()
    async with factory() as session:
        await InvitationsService.revoke_invitation(session, tid, invitation_id, ctx.user_id)
        return {"success": True, "message": "Invitation revoked"}


@router.post("/invitations/accept")
async def accept_invitation(
    body: schemas.AcceptInvitationRequest,
    ctx: AuthContext = Depends(authorize()),
):
    from app.core.tenancy.context import get_tenant_context, set_platform_context
    prev = get_tenant_context()
    set_platform_context(user_id=ctx.user_id)
    try:
        factory = get_session_factory()
        async with factory() as session:
            result = await InvitationsService.accept_invitation(
                session, body.token, ctx.uid, ctx.email
            )
            return result
    finally:
        from app.core.tenancy.context import set_tenant_context
        set_tenant_context(prev)


@router.get("/me", response_model=schemas.MyAccessResponse)
async def my_access(ctx: AuthContext = Depends(authorize())):
    # Keep the legacy projection during rollout: users without a contextual
    # assignment must still see the capabilities their old role implies.
    return await AccessService.my_access(
        _tenant(ctx),
        ctx.user_id,
        fallback_persona=LEGACY_PERSONA.get(ctx.role, ctx.role),
    )


@router.get("/role-templates", response_model=schemas.RoleTemplateListResponse)
async def get_role_templates(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ROLE_MANAGE])),
):
    tid = _tenant(ctx)
    from datetime import UTC, datetime

    from app.core.rbac.permissions import PERMISSION_SCOPE, Permission
    from app.core.rbac.system_roles import ROLE_TEMPLATE_KEYS, ROLE_TEMPLATES
    from app.core.tenancy.capabilities import PERMISSION_TO_CAPABILITIES
    from app.core.tenancy.entitlements import effective_modules
    from app.models.institution_module import InstitutionModule
    from app.models.institution_role import InstitutionRole

    factory = get_session_factory()
    async with factory() as session:
        module_rows = (await session.execute(
            select(
                InstitutionModule.module_code,
                InstitutionModule.enabled,
                InstitutionModule.expires_at,
            ).where(InstitutionModule.institution_id == tid)
        )).all()
        existing = (await session.execute(
            select(InstitutionRole.role_key).where(InstitutionRole.institution_id == tid)
        )).scalars().all()

    modules = effective_modules(
        [(code, bool(enabled), expires) for code, enabled, expires in module_rows],
        now=datetime.now(UTC),
    )
    bought = {str(m) for m in modules}
    from app.core.tenancy.access import module_ceiling
    ceiling = module_ceiling(frozenset(bought))

    existing_keys = set(existing or [])
    actor_perms = set(ctx.permissions or [])

    templates_out = []
    for t in ROLE_TEMPLATES:
        if t.key == "super_admin":
            continue
        if str(t.scope_class) == "platform":
            continue
        # filter permissions by enabled modules (module_ceiling)
        enabled_perms = [p for p in t.permissions if p.value in ceiling]
        if not enabled_perms:
            continue
        perm_values = [p.value for p in enabled_perms]
        grantable = [pv for pv in perm_values if pv in actor_perms]
        caps = []
        for pv in perm_values:
            caps.extend(PERMISSION_TO_CAPABILITIES.get(pv, []))
        caps = sorted(set(caps))
        max_rank = 100  # actor assumed admin-level; anti-escalation enforced on save
        templates_out.append(schemas.RoleTemplateResponse(
            template_key=t.key,
            name=t.name,
            description=t.description,
            category=t.category,
            axis=t.axis,
            scope_class=t.scope_class.value if hasattr(t.scope_class, "value") else str(t.scope_class),
            rank=t.rank,
            permissions=perm_values,
            grantable_permissions=grantable,
            non_grantable_count=len(perm_values) - len(grantable),
            capabilities=caps,
            already_exists=t.key in existing_keys,
            can_create_directly=t.rank <= max_rank,
        ))

    return schemas.RoleTemplateListResponse(templates=templates_out)
