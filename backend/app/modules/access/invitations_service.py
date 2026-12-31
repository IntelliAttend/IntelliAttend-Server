"""Staff invitation service (Phase 5)."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select

from app.core.tenancy.versioning import bump_entitlement_version
from app.models.institution_role import InstitutionRole, InstitutionRolePermission, UserRole
from app.models.staff_invitation import StaffInvitation
from app.models.user import User
from app.models.user_campus import UserCampus
from app.modules.access import schemas
from app.modules.access.service import AccessService
from app.modules.platform import roles_service
from app.modules.platform.service import record_audit


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class InvitationsService:
    @staticmethod
    async def create_invitation(session, institution_id, data: dict, actor_id: str | None) -> dict:
        email = (data.get("email") or "").strip().lower()
        name = (data.get("name") or "").strip() or None
        role_key = (data.get("role_key") or "").strip()
        scope_type = data.get("scope_type")
        scope_id = data.get("scope_id")
        campus_ids = data.get("campus_ids") or []
        confirm = bool(data.get("confirm_high_privilege"))
        expires_in = int(data.get("expires_in_hours") or 72)
        if not email or "@" not in email:
            raise ValueError("INVALID_EMAIL")

        role_def = (await session.execute(select(InstitutionRole).where(InstitutionRole.institution_id == institution_id, InstitutionRole.role_key == role_key))).scalar_one_or_none()
        if role_def is None:
            raise ValueError("ROLE_NOT_FOUND")
        if not role_def.is_active:
            raise ValueError("ROLE_INACTIVE")
        if role_key == "super_admin":
            raise ValueError("SUPER_ADMIN_NOT_ALLOWED")
        if getattr(role_def, "scope_class", None) == "platform":
            raise ValueError("SUPER_ADMIN_NOT_ALLOWED")

        campus_ids = await AccessService._validate_campuses(session, institution_id, campus_ids)

        role_perms = {
            r.permission: r.allowed
            for r in (await session.execute(
                select(InstitutionRolePermission).where(
                    InstitutionRolePermission.institution_id == institution_id,
                    InstitutionRolePermission.role_key == role_key,
                )
            )).scalars().all()
        }

        if actor_id is not None:
            actor_perms, actor_max_rank, actor_scope = await roles_service._resolve_actor_context(
                session, institution_id, actor_id
            )
        else:
            actor_perms, actor_max_rank, actor_scope = frozenset(), 0, None
            from app.core.rbac.permissions import Permission
            actor_perms = frozenset(p.value for p in Permission)
            actor_max_rank = 100
            actor_scope = None

        roles_service._check_anti_escalation(
            actor_perms=actor_perms,
            actor_max_rank=actor_max_rank,
            actor_scope=actor_scope,
            granted_permissions=role_perms,
            target_rank=role_def.rank,
            target_scope_class=role_def.scope_class,
        )

        is_high = bool(role_perms.get("role:manage", False) or role_perms.get("access:assign", False))
        if is_high and not confirm:
            raise ValueError("CONFIRMATION_REQUIRED")

        token = secrets.token_urlsafe(32)
        token_hash = _hash_token(token)
        invitation_id = f"inv_{uuid.uuid4().hex[:20]}"
        expires_at = datetime.now(UTC) + timedelta(hours=expires_in)

        invitation = StaffInvitation(
            id=invitation_id,
            institution_id=institution_id,
            email=email,
            name=name,
            role_key=role_key,
            scope_type=scope_type,
            scope_id=scope_id,
            campus_ids=campus_ids,
            token_hash=token_hash,
            invited_by_user_id=actor_id or "",
            expires_at=expires_at,
        )
        session.add(invitation)
        await record_audit(
            session, actor_id=actor_id, actor_email=None,
            institution_id=institution_id, action="STAFF_INVITED",
            detail={"invitation_id": invitation_id, "email": email, "role_key": role_key},
        )
        await session.commit()

        return {
            "id": invitation_id,
            "institution_id": institution_id,
            "email": email,
            "name": name,
            "role_key": role_key,
            "scope_type": scope_type,
            "scope_id": scope_id,
            "campus_ids": campus_ids,
            "expires_at": expires_at,
            "accepted_at": None,
            "revoked_at": None,
            "created_at": invitation.created_at,
            "invite_token": token,
        }

    @staticmethod
    async def list_invitations(session, institution_id, limit: int, offset: int) -> list[dict]:
        rows = (await session.execute(
            select(StaffInvitation).where(StaffInvitation.institution_id == institution_id)
            .order_by(StaffInvitation.created_at.desc())
            .limit(limit).offset(offset)
        )).scalars().all()
        return [
            {
                "id": r.id,
                "institution_id": r.institution_id,
                "email": r.email,
                "name": r.name,
                "role_key": r.role_key,
                "scope_type": r.scope_type,
                "scope_id": r.scope_id,
                "campus_ids": r.campus_ids or [],
                "expires_at": r.expires_at,
                "accepted_at": r.accepted_at,
                "revoked_at": r.revoked_at,
                "created_at": r.created_at,
            }
            for r in rows
        ]

    @staticmethod
    async def revoke_invitation(session, institution_id, invitation_id: str, actor_id: str | None = None) -> None:
        row = (await session.execute(
            select(StaffInvitation).where(
                StaffInvitation.id == invitation_id,
                StaffInvitation.institution_id == institution_id,
            )
        )).scalar_one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail={"error_code": "INVITATION_NOT_FOUND"})
        if row.revoked_at is None and row.accepted_at is None:
            row.revoked_at = datetime.now(UTC)
        await record_audit(
            session, actor_id=actor_id, actor_email=None,
            institution_id=institution_id, action="STAFF_INVITATION_REVOKED",
            detail={"invitation_id": invitation_id},
        )
        await session.commit()

    @staticmethod
    async def accept_invitation(session, token: str, firebase_uid: str, email: str) -> dict:
        token_hash = _hash_token(token)
        # Platform SECURITY DEFINER helper resolves the cross-tenant invite by
        # token_hash; verified Firebase email must still match below.
        from sqlalchemy import text
        inv_row = (await session.execute(
            text("SELECT id, institution_id FROM lookup_staff_invitation_by_token_hash(:h)"),
            {"h": token_hash},
        )).mappings().first()
        if inv_row is None:
            raise HTTPException(status_code=404, detail={"error_code": "INVITATION_NOT_FOUND"})
        row = (await session.execute(
            select(StaffInvitation).where(StaffInvitation.id == inv_row["id"], StaffInvitation.institution_id == inv_row["institution_id"]).with_for_update()
        )).scalar_one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail={"error_code": "INVITATION_NOT_FOUND"})
        if row.accepted_at is not None:
            raise HTTPException(status_code=409, detail={"error_code": "INVITATION_ALREADY_USED"})
        if row.revoked_at is not None:
            raise HTTPException(status_code=409, detail={"error_code": "INVITATION_REVOKED"})
        if row.expires_at <= datetime.now(UTC):
            raise HTTPException(status_code=410, detail={"error_code": "INVITATION_EXPIRED"})
        if (email or "").strip().lower() != (row.email or "").strip().lower():
            raise HTTPException(status_code=403, detail={"error_code": "EMAIL_MISMATCH"})

        institution_id = row.institution_id
        # find or create user
        user = (await session.execute(
            select(User).where(User.institution_id == institution_id, User.email == row.email)
        )).scalar_one_or_none()
        if user is None:
            user = (await session.execute(
                select(User).where(User.firebase_uid == firebase_uid, User.institution_id == institution_id)
            )).scalar_one_or_none()

        user_id = None
        if user is None:
            user_id = f"usr_{uuid.uuid4().hex[:16]}"
            user = User(
                id=user_id,
                institution_id=institution_id,
                email=row.email,
                name=row.name or row.email.split("@")[0],
                role="staff",
                firebase_uid=firebase_uid,
                auth_status="active",
                is_active=True,
                first_login_completed=True,
            )
            session.add(user)
        else:
            user_id = user.id
            user.firebase_uid = firebase_uid
            user.is_active = True
            user.auth_status = "active"
            user.first_login_completed = True

        # role assignment
        session.add(UserRole(
            id=f"ur_{uuid.uuid4().hex[:20]}",
            institution_id=institution_id,
            user_id=user_id,
            role_key=row.role_key,
            scope_type=row.scope_type,
            scope_id=row.scope_id,
            granted_by=row.invited_by_user_id,
        ))
        await AccessService._replace_user_campuses(
            session, institution_id, user_id, row.campus_ids or [], row.invited_by_user_id
        )

        row.accepted_at = datetime.now(UTC)
        row.accepted_by_user_id = user_id
        await bump_entitlement_version(session, institution_id)
        await record_audit(
            session, actor_id=user_id, actor_email=row.email,
            institution_id=institution_id, action="STAFF_INVITATION_ACCEPTED",
            detail={"invitation_id": row.id, "user_id": user_id, "role_key": row.role_key},
        )
        await session.commit()

        return {
            "success": True,
            "institution_id": institution_id,
            "user_id": user_id,
            "role_key": row.role_key,
        }
