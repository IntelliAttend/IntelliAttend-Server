"""Super-admin-managed user groups.

A group bundles people and scoped roles. Members inherit every role assigned
to the group; their effective access is the union of direct and group policies.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy.context import tenant_scope
from app.models.institution_user_group import (
    InstitutionUserGroup,
    InstitutionUserGroupMember,
    InstitutionUserGroupRole,
)
from app.models.user import User
from app.modules.platform.service import record_audit

KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_]{2,39}$")
from app.core.rbac.scope_class import ASSIGNMENT_SCOPE_TYPES as SCOPE_TYPES


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


async def list_groups(session: AsyncSession, institution_id: str) -> list[dict[str, Any]]:
    groups = (
        await session.execute(
            select(InstitutionUserGroup).where(
                InstitutionUserGroup.institution_id == institution_id
            ).order_by(InstitutionUserGroup.name)
        )
    ).scalars().all()
    members = (
        await session.execute(
            select(InstitutionUserGroupMember).where(
                InstitutionUserGroupMember.institution_id == institution_id
            )
        )
    ).scalars().all()
    roles = (
        await session.execute(
            select(InstitutionUserGroupRole).where(
                InstitutionUserGroupRole.institution_id == institution_id
            )
        )
    ).scalars().all()
    users = (
        await session.execute(select(User.id, User.name, User.email).where(
            User.institution_id == institution_id
        ))
    ).all()
    names = {row[0]: row[1] or row[2] for row in users}

    return [
        {
            "id": group.id,
            "group_key": group.group_key,
            "name": group.name,
            "description": group.description,
            "is_active": bool(group.is_active),
            "members": [
                {"user_id": m.user_id, "name": names.get(m.user_id, m.user_id)}
                for m in members if m.group_id == group.id
            ],
            "roles": [
                {
                    "role_key": r.role_key,
                    "scope_type": r.scope_type,
                    "scope_id": r.scope_id,
                }
                for r in roles if r.group_id == group.id
            ],
        }
        for group in groups
    ]


async def save_group(
    session: AsyncSession, *, institution_id: str, group_id: str | None,
    group_key: str, name: str, description: str | None, is_active: bool,
    actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    if not KEY_PATTERN.match(group_key or ""):
        raise HTTPException(status_code=400, detail={"error_code": "INVALID_GROUP_KEY"})
    if not name or not name.strip():
        raise HTTPException(status_code=400, detail={"error_code": "NAME_REQUIRED"})
    with tenant_scope(institution_id, role="super_admin", status="platform"):
        row = await session.get(InstitutionUserGroup, group_id) if group_id else None
        if row is None:
            row = InstitutionUserGroup(
                id=_new_id("grp"), institution_id=institution_id, created_by=actor_id
            )
            session.add(row)
        row.group_key = group_key
        row.name = name.strip()
        row.description = description
        row.is_active = bool(is_active)
        row.updated_at = __import__("datetime").datetime.now(__import__("datetime").UTC)
        await session.flush()
        await record_audit(
            session, actor_id=actor_id, actor_email=actor_email,
            institution_id=institution_id, action="USER_GROUP_SAVED",
            detail={"group_id": row.id, "group_key": group_key},
        )
        await session.commit()
    return {"group_id": row.id, "saved": True}


async def delete_group(
    session: AsyncSession, *, institution_id: str, group_id: str,
    actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    with tenant_scope(institution_id, role="super_admin", status="platform"):
        row = await session.get(InstitutionUserGroup, group_id)
        if row is None or row.institution_id != institution_id:
            raise HTTPException(status_code=404, detail={"error_code": "GROUP_NOT_FOUND"})
        await session.delete(row)  # cascade removes members and roles
        await record_audit(
            session, actor_id=actor_id, actor_email=actor_email,
            institution_id=institution_id, action="USER_GROUP_DELETED",
            detail={"group_id": group_id},
        )
        await session.commit()
    return {"group_id": group_id, "deleted": True}


async def change_member(
    session: AsyncSession, *, institution_id: str, group_id: str,
    user_id: str, add: bool, actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    with tenant_scope(institution_id, role="super_admin", status="platform"):
        group = await session.get(InstitutionUserGroup, group_id)
        if group is None or group.institution_id != institution_id:
            raise HTTPException(status_code=404, detail={"error_code": "GROUP_NOT_FOUND"})
        user = await session.get(User, user_id)
        if user is None or user.institution_id != institution_id:
            raise HTTPException(status_code=404, detail={"error_code": "USER_NOT_FOUND"})
        row = (
            await session.execute(
                select(InstitutionUserGroupMember).where(
                    InstitutionUserGroupMember.group_id == group_id,
                    InstitutionUserGroupMember.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        if add and row is None:
            session.add(InstitutionUserGroupMember(
                id=_new_id("gm"), institution_id=institution_id,
                group_id=group_id, user_id=user_id, added_by=actor_id,
            ))
        elif not add and row is not None:
            await session.delete(row)
        await record_audit(
            session, actor_id=actor_id, actor_email=actor_email,
            institution_id=institution_id,
            action="USER_GROUP_MEMBER_ADDED" if add else "USER_GROUP_MEMBER_REMOVED",
            detail={"group_id": group_id, "user_id": user_id},
        )
        await session.commit()
    return {"group_id": group_id, "user_id": user_id, "added": add}


async def change_group_role(
    session: AsyncSession, *, institution_id: str, group_id: str,
    role_key: str, scope_type: str | None, scope_id: str | None,
    add: bool, actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    if scope_type is not None and scope_type not in SCOPE_TYPES:
        raise HTTPException(status_code=400, detail={"error_code": "INVALID_SCOPE_TYPE"})
    with tenant_scope(institution_id, role="super_admin", status="platform"):
        group = await session.get(InstitutionUserGroup, group_id)
        if group is None or group.institution_id != institution_id:
            raise HTTPException(status_code=404, detail={"error_code": "GROUP_NOT_FOUND"})

        # Anti-escalation: actor must hold all permissions of the role being assigned
        from app.models.institution_role import InstitutionRole, InstitutionRolePermission
        from app.modules.platform.roles_service import (
            _check_anti_escalation,
            _resolve_actor_context,
        )
        role = await session.get(InstitutionRole, (institution_id, role_key))
        if role is not None:
            actor_perms, actor_max_rank, actor_scope = await _resolve_actor_context(
                session, institution_id, actor_id
            )
            role_perms = {
                r.permission: r.allowed
                for r in (await session.execute(
                    select(InstitutionRolePermission).where(
                        InstitutionRolePermission.institution_id == institution_id,
                        InstitutionRolePermission.role_key == role_key,
                    )
                )).scalars().all()
            }
            _check_anti_escalation(
                actor_perms=actor_perms,
                actor_max_rank=actor_max_rank,
                actor_scope=actor_scope,
                granted_permissions=role_perms,
                target_rank=role.rank,
                target_scope_class=role.scope_class,
            )

        row = (
            await session.execute(
                select(InstitutionUserGroupRole).where(
                    InstitutionUserGroupRole.group_id == group_id,
                    InstitutionUserGroupRole.role_key == role_key,
                    InstitutionUserGroupRole.scope_type.is_(scope_type) if scope_type is None
                    else InstitutionUserGroupRole.scope_type == scope_type,
                    InstitutionUserGroupRole.scope_id.is_(scope_id) if scope_id is None
                    else InstitutionUserGroupRole.scope_id == scope_id,
                )
            )
        ).scalar_one_or_none()
        if add and row is None:
            session.add(InstitutionUserGroupRole(
                id=_new_id("gr"), institution_id=institution_id,
                group_id=group_id, role_key=role_key,
                scope_type=scope_type, scope_id=scope_id, granted_by=actor_id,
            ))
        elif not add and row is not None:
            await session.delete(row)
        await record_audit(
            session, actor_id=actor_id, actor_email=actor_email,
            institution_id=institution_id,
            action="USER_GROUP_ROLE_ADDED" if add else "USER_GROUP_ROLE_REMOVED",
            detail={"group_id": group_id, "role_key": role_key,
                    "scope_type": scope_type, "scope_id": scope_id},
        )
        await session.commit()
    return {"group_id": group_id, "role_key": role_key, "added": add}
