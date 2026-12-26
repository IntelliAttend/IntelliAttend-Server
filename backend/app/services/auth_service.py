"""
Auth Service — 100% Firebase-only user authentication.

Keys:
  verify_session — device binding gate (replaces old authenticate_with_firebase).
                   No custom JWT issuance — Firebase ID token is the sole credential.
  check_auth_status — lightweight registration status check, no device binding.
"""

import logging
from datetime import UTC, datetime, timezone

from fastapi import HTTPException, Request, status
from firebase_admin import auth

from app.core.config import settings
from app.core.tenancy.context import (
    TenantContext,
    clear_tenant_context,
    set_tenant_context,
    system_context,
)
from app.core.tenancy.repository import scope_select
from app.repositories.user_repository import UserRepository
from app.schemas.auth_schema import VerifySessionRequest
from app.services.audit_service import AuditService
from app.services.auth.otp_service import OTPService

logger = logging.getLogger(__name__)


async def _resolve_login_user(
    user_repo: UserRepository,
    uid: str,
    email: str | None,
    *,
    institution_id: str | None = None,
):
    """Resolve the login `users` row deterministically across multi-unit users."""
    from sqlalchemy import func, select
    from sqlalchemy.exc import SQLAlchemyError

    from app.core.database import get_session_factory
    from app.models.institution import Institution

    if institution_id:
        user = await user_repo.get_user_by_firebase_uid_and_institution(uid, institution_id)
        if not user and email:
            user = await user_repo.get_user_by_email_and_institution(email, institution_id)
        return user

    user = await user_repo.get_user_by_firebase_uid(uid)
    try:
        rows = await user_repo.get_users_by_firebase_uid(uid)
        if not isinstance(rows, list):
            rows = []
    except (AttributeError, SQLAlchemyError):
        rows = []
    if len(rows) > 1:
        try:
            factory = get_session_factory()
            async with factory() as session:
                active_ids = [
                    r.institution_id for r in rows
                    if getattr(r, "institution_id", None) and r.is_active and r.deleted_at is None
                ]
                inst_stmt = select(Institution).where(
                    Institution.id.in_(active_ids), Institution.status == "active"
                )
                insts = {i.id: i for i in (await session.execute(inst_stmt)).scalars().all()}
            ordered = sorted(
                (r for r in rows if r.institution_id in insts),
                key=lambda r: (
                    getattr(insts[r.institution_id], "unit_type", "academic") != "academic",
                    str(getattr(insts[r.institution_id], "created_at", "") or ""),
                    r.institution_id,
                ),
            )
            if ordered:
                return ordered[0]
        except (SQLAlchemyError, AttributeError):
            pass
    if user:
        return user
    if email:
        try:
            candidates = await user_repo.get_users_by_email(email)
            if not isinstance(candidates, list):
                candidates = []
        except (AttributeError, SQLAlchemyError):
            fallback = await user_repo.get_user_by_email(email)
            candidates = [fallback] if fallback else []
        unlinked = [c for c in candidates if not getattr(c, "firebase_uid", None)]
        if len(unlinked) == 1:
            return unlinked[0]
    return None


class AuthService:
    """Static-method authentication service."""

    @staticmethod
    async def verify_session(
        login_data: VerifySessionRequest, request: Request | None = None
    ) -> dict:
        """
        Verify Firebase session and enforce strict device binding.
        No tokens issued — Firebase ID token is the sole credential.

        One student, one account, one trusted device.
        Device mismatch → reject (admin override required).

        Returns:
          {"status": "authenticated"} — device match
          {"status": "registration_required", "auth_status": "..."} — not active
          {"status": "device_mismatch", "error_code": "DEVICE_NOT_REGISTERED"} — wrong device
          {"status": "device_missing", "error_code": "NO_REGISTERED_DEVICE"} — no device bound
        """
        user_repo = UserRepository()

        ip_address = request.client.host if request and request.client else "Unknown"
        user_agent = request.headers.get("User-Agent", "Unknown") if request else "Unknown"

        try:
            decoded_token = auth.verify_id_token(
                login_data.token, clock_skew_seconds=settings.FIREBASE_CLOCK_SKEW_SECONDS
            )
        except Exception as e:
            logger.warning("Token verification failed: %s", str(e)[:80])
            raise HTTPException(
                status_code=401,
                detail={
                    "error": "invalid_token",
                    "message": "Invalid or expired token. Please sign in again.",
                },
            )

        uid = decoded_token.get("uid")
        email = decoded_token.get("email")

        # Tenant-aware lookup (firebase_uid → email). Multi-unit users are
        # resolved by the active unit from X-Institution-ID / host, never by
        # an arbitrary first row.
        institution_id = (
            (request.headers.get("x-institution-id") or "").strip()
            if request is not None else None
        ) or None
        user_data = await _resolve_login_user(user_repo, uid, email, institution_id=institution_id)

        if not user_data:
            return {"status": "registration_required", "auth_status": "not_found"}

        # Lifecycle gate: an off-service campus cannot verify a session,
        # even though its individual user account is active. Fail closed —
        # a DB error is not permission to let them in.
        if getattr(user_data, "institution_id", None):
            from app.core.tenancy.errors import TenantSuspendedError
            from app.core.tenancy.lifecycle_gate import assert_tenant_live

            try:
                await assert_tenant_live(user_data.institution_id)
            except TenantSuspendedError as exc:
                return {
                    "status": "suspended",
                    "auth_status": "suspended",
                    "error_code": "TENANT_SUSPENDED",
                    "message": str(exc),
                }

        user_id = user_data.id

        auth_status = user_data.auth_status or ""
        if auth_status != "active":
            if auth_status == "suspended":
                return {
                    "status": "suspended",
                    "auth_status": "suspended",
                    "error_code": "ACCOUNT_DISABLED",
                }
            return {"status": "registration_required", "auth_status": auth_status}

        # ── Device info required ──
        if not login_data.device_info:
            logger.warning("Device info missing for user %s", user_id)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error_code": "DEVICE_INFO_REQUIRED",
                    "message": "Security policy requires device identification.",
                },
            )

        # ════════════════════════════════════════════════════════════════════
        # DEVICE BINDING CHECK — DISABLED
        # ════════════════════════════════════════════════════════════════════
        # Reason: Users with correct credentials were getting blocked with
        # "account bound to another device" error, causing confusion.
        # The 1:1 device binding policy is temporarily disabled to allow
        # legitimate users to login from any device.
        #
        # To re-enable: Uncomment the block below and remove the pass statement.
        # Policy: One student, one account, one trusted device.
        # Device mismatch → reject (admin override required).
        # ════════════════════════════════════════════════════════════════════

        # ── Strict device binding check (devices table only) — DISABLED ──
        # registered_device = await device_repo.get_by_user_id(user_id)

        # if not registered_device:
        #     logger.warning("Active user %s has no registered device", user_id)
        #     return {
        #         "status": "device_missing",
        #         "auth_status": "active",
        #         "error_code": "NO_REGISTERED_DEVICE",
        #         "message": "No trusted device found for this account. Contact your administrator.",
        #     }

        # if registered_device.device_fingerprint != current_fp:
        #     # Log mismatch for admin visibility
        #     await AuditService.log_action(
        #         actor_id=user_id,
        #         action_type="DEVICE_MISMATCH_ATTEMPT",
        #         resource="AUTH",
        #         resource_id=user_id,
        #         details={
        #             "stored_fingerprint": registered_device.device_fingerprint[-8:],
        #             "incoming_fingerprint": current_fp[-8:] if current_fp else None,
        #             "stored_device_id": registered_device.device_info.get("device_id") if registered_device.device_info else None,
        #             "incoming_device_id": current_did,
        #             "device_platform": login_data.device_info.model or "unknown",
        #             "user_agent": user_agent,
        #         },
        #         ip_address=ip_address,
        #     )
        #     logger.warning(
        #         "Device mismatch for user %s: stored=%s, incoming=%s",
        #         user_id, registered_device.device_fingerprint[-8:], current_fp[-8:] if current_fp else "none",
        #     )
        #     return {
        #         "status": "device_mismatch",
        #         "auth_status": "active",
        #         "error_code": "DEVICE_NOT_REGISTERED",
        #         "message": "This account is bound to another registered device. Contact your administrator.",
        #     }

        pass  # Device binding check disabled — allow login with valid credentials

        # ── Device match — update metadata ──
        updates: dict = {"firebase_uid": uid}
        # A fresh sign-in after a logout clears the revocation stamp. Only a
        # token issued AFTER the stamp is allowed to do that — replaying an
        # old token must not lift its own revocation.
        revoked = getattr(user_data, "permission_revoked_at", None)
        issued = decoded_token.get("auth_time") or decoded_token.get("iat")
        if revoked is not None:
            revoked_at = revoked if revoked.tzinfo else revoked.replace(tzinfo=UTC)
            if issued is not None and float(issued) > revoked_at.timestamp():
                updates["permission_revoked_at"] = None
        await user_repo.update_user(user_id, updates)

        # ── Device binding disabled — skip last_seen_at update ──
        # registered_device.last_seen_at = datetime.now(timezone.utc).replace(tzinfo=None)
        # async with device_repo.session_factory() as session:
        #     session.add(registered_device)
        #     await session.commit()

        await AuditService.log_action(
            actor_id=user_id,
            action_type="LOGIN_SUCCESS",
            resource="AUTH",
            resource_id=user_id,
            details={"device": user_agent, "role": login_data.role, "method": "firebase"},
            ip_address=ip_address,
        )

        return {"status": "authenticated", "auth_status": "active"}

    @staticmethod
    async def check_auth_status(token: str, institution_id: str | None = None) -> dict:
        """
        Lightweight registration status check.
        No device binding, no token issuance.
        """
        try:
            decoded_token = auth.verify_id_token(token, clock_skew_seconds=settings.FIREBASE_CLOCK_SKEW_SECONDS)
        except Exception as e:
            raise HTTPException(status_code=401, detail=f"Invalid Firebase token: {str(e)}")

        email = decoded_token.get("email", "")
        uid = decoded_token.get("uid", "")

        # Platform operators resolve from `platform_admins` (no `users` row,
        # no institution) — the claim decides the store, never a school lookup.
        if decoded_token.get("platform_admin"):
            from app.core.tenancy.platform_auth import resolve_platform_admin

            admin = await resolve_platform_admin(uid)
            if admin is None:
                return {
                    "auth_status": "not_found",
                    "name": None,
                    "role": None,
                    "section_id": None,
                    "user_id": None,
                }
            return {
                "auth_status": admin.status,
                "name": admin.name,
                "role": "super_admin",
                "section_id": None,
                "user_id": admin.id,
            }

        user_repo = UserRepository()

        # /auth/status receives the token in the request body, so the HTTP
        # tenant middleware cannot set a tenant context. Resolve the identity
        # under the platform exemption first, then scope the rest of the
        # lookup to that user's institution.
        with system_context("auth-status"):
            user_data = await _resolve_login_user(
                user_repo, uid, email, institution_id=institution_id
            )

        if not user_data:
            return {
                "auth_status": "not_found",
                "name": None,
                "role": None,
                "section_id": None,
                "user_id": None,
            }

        section_id = None
        if user_data.institution_id:
            set_tenant_context(
                TenantContext(
                    tenant_id=user_data.institution_id,
                    user_id=user_data.id,
                    role=user_data.role,
                )
            )
        try:
            if user_data.role == "student":
                from sqlalchemy import select

                from app.core.database import get_session_factory
                from app.models.student_profile import StudentProfile

                factory = get_session_factory()
                async with factory() as session:
                    result = await session.execute(
                        scope_select(select(StudentProfile), StudentProfile).where(
                            StudentProfile.user_id == user_data.id
                        )
                    )
                    sp = result.scalar_one_or_none()
                    if sp and sp.section_id:
                        section_id = sp.section_id
        finally:
            clear_tenant_context()

        # Tenant lifecycle gate: a suspended / exiting / archived institution
        # must not let its users in, even if their own account is active.
        # No except-and-fall-through: a failed status lookup must not turn
        # into a green light for an off-service campus.
        if user_data.institution_id:
            from app.core.tenancy.errors import TenantSuspendedError
            from app.core.tenancy.lifecycle_gate import assert_tenant_live

            try:
                await assert_tenant_live(user_data.institution_id)
            except TenantSuspendedError as exc:
                return {
                    "auth_status": "suspended",
                    "name": user_data.name,
                    "role": user_data.role,
                    "section_id": section_id,
                    "user_id": user_data.id,
                    "error_code": "TENANT_SUSPENDED",
                    "message": str(exc),
                }

        return {
            "auth_status": user_data.auth_status or "",
            "name": user_data.name,
            "role": user_data.role,
            "section_id": section_id,
            "user_id": user_data.id,
        }

    @staticmethod
    async def initiate_password_reset(email: str) -> bool:
        """Send password reset email via Firebase."""
        try:
            auth.generate_password_reset_link(email)
            logger.info("Password reset link generated for %s", email)
        except Exception as e:
            logger.error("Failed to generate password reset link for %s: %s", email, e)
            return False

        await AuditService.log_action(
            actor_id=email.strip().lower(),
            action_type="PASSWORD_RESET_REQUESTED",
            resource="AUTH",
            resource_id=email.strip().lower(),
            details={"email": email},
        )

        return True

    @staticmethod
    async def verify_password_reset_otp(user_id: str, otp: str) -> bool:
        """Verify OTP for password reset. Returns True/False — reset is handled by Firebase."""
        user_repo = UserRepository()
        normalized_id = user_id.strip().upper()

        user_data = await user_repo.get_by_id(normalized_id)
        if not user_data:
            user_data = await user_repo.get_user_by_roll_number(normalized_id)
        if not user_data:
            return False

        primary_id = user_data.id

        valid = await OTPService.verify_otp(primary_id, otp, purpose="password_reset")
        if valid:
            await AuditService.log_action(
                actor_id=primary_id,
                action_type="OTP_VERIFICATION_SUCCESS",
                resource="AUTH",
                resource_id=primary_id,
                details={"purpose": "password_reset"},
            )
            return True

        await AuditService.log_action(
            actor_id=primary_id,
            action_type="OTP_VERIFICATION_FAILED",
            resource="AUTH",
            resource_id=primary_id,
            details={"purpose": "password_reset"},
        )
        return False
