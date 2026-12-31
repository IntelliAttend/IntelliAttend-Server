"""
Authentication API routes — 100% Firebase-only user auth.

Endpoint matrix:
  Level 1 (authorize(require_active=False)): /register/send-otp, /register/verify-otp,
                                           /register/complete, /auth/status
  Level 2 (authorize()):                   /auth/verify-session, /logout

There is one authentication path now. The old `app/api/deps.py` chain —
`get_authenticated_user` and `get_current_user` — is gone; `authorize()`
covers both, with `require_active` distinguishing the onboarding paths
from the application ones.
"""

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.core.authorization import AuthContext, authorize
from app.core.limiter import auth_limiter, get_auth_key, get_ip_key, limiter
from app.core.tenancy.repository import scope_select
from app.schemas.auth_schema import (
    AuthStatusRequest,
    AuthStatusResponse,
    OTPVerifyRequest,
    RegisterCompleteRequest,
    VerifySessionRequest,
    VerifySessionResponse,
)
from app.services.audit_service import AuditService
from app.services.auth_service import AuthService

logger = logging.getLogger(__name__)

router = APIRouter()


async def _revoke_firebase_refresh_tokens(uid: str) -> None:
    """Revoke a user's Firebase refresh tokens (best effort, real Firebase).

    Kept as its own function so it can be patched in tests without depending
    on how ``firebase_admin.auth`` is imported (the test suite swaps it for a
    MagicMock). The Admin SDK call is synchronous, so it runs off the loop.
    """
    import anyio
    from firebase_admin import auth as firebase_auth

    await anyio.to_thread.run_sync(firebase_auth.revoke_refresh_tokens, uid)


@router.post("/status", response_model=AuthStatusResponse)
@limiter.limit("20/minute", key_func=get_auth_key)
async def auth_status(request: Request, body: AuthStatusRequest):
    """
    Lightweight registration status check.
    Verifies Firebase ID token, looks up user in PostgreSQL.
    No device binding, no token issuance — safe to call before registration.
    """
    try:
        return await AuthService.check_auth_status(
            body.token,
            institution_id=(request.headers.get("x-institution-id") or "").strip() or None,
        )
    except Exception as e:
        logger.exception("auth_status failed: %s", e)
        raise


class SessionCookieRequest(BaseModel):
    id_token: str


def _cookie_secure(request: Request) -> bool:
    return request.url.scheme == "https"


def _cookie_samesite(request: Request) -> str:
    # SameSite=None requires Secure; on local http dev use Lax.
    return "none" if _cookie_secure(request) else "lax"


@router.post("/session")
@limiter.limit("20/minute", key_func=get_auth_key)
async def set_session_cookie(request: Request, body: SessionCookieRequest, response: Response):
    """Exchange a verified Firebase ID token for an httpOnly session cookie.

    The cookie carries the same Firebase ID token the SPA would otherwise
    keep in localStorage; `ia_session` is read by authorize() when no
    Bearer header is present. Verification reuses the status check, so an
    unregistered/invalid token never yields a cookie.
    """
    from app.core.authorization import SESSION_COOKIE

    await AuthService.check_auth_status(body.id_token)
    response.set_cookie(
        SESSION_COOKIE,
        body.id_token,
        httponly=True,
        secure=_cookie_secure(request),
        samesite=_cookie_samesite(request),
        path="/",
        max_age=3600,
    )
    return {"status": "session_set"}


@router.delete("/session")
async def clear_session_cookie(request: Request, response: Response):
    """Clear the httpOnly session cookie (logout)."""
    from app.core.authorization import SESSION_COOKIE

    response.delete_cookie(
        SESSION_COOKIE, path="/", samesite=_cookie_samesite(request), secure=_cookie_secure(request),
    )
    return {"status": "session_cleared"}


@router.post("/verify-session", response_model=VerifySessionResponse)
@limiter.limit("10/minute", key_func=get_auth_key)
async def auth_verify_session(request: Request, body: VerifySessionRequest):
    """
    Verify Firebase session and enforce device binding (Last-Login-Wins).
    No tokens issued — Firebase ID token is the only credential.
    Returns authenticated or registration_required status.
    """
    return await AuthService.verify_session(body, request)


@router.post("/register/send-otp")
@limiter.limit("5/minute", key_func=get_auth_key)
async def register_send_otp(
    request: Request,
    ctx: AuthContext = Depends(authorize(require_active=False)),
):
    """Generate and send OTP to the authenticated user's institutional email."""
    from app.services.registration_pipeline_service import RegistrationPipelineService

    service = RegistrationPipelineService()
    return await service.send_otp(ctx)


@router.post("/register/verify-otp")
@limiter.limit("10/minute", key_func=get_auth_key)
async def register_verify_otp(
    request: Request,
    body: OTPVerifyRequest,
    ctx: AuthContext = Depends(authorize(require_active=False)),
):
    """Pre-check OTP validity before password entry. Does NOT consume the OTP."""
    from app.repositories.otp_repository import OTPVerification

    otp_repo = OTPVerification()
    valid = await otp_repo.verify(ctx.user_id, body.otp, consume=False)
    if not valid:
        raise HTTPException(
            status_code=400,
            detail={"message": "Invalid or expired OTP.", "error_code": "INVALID_OTP"},
        )
    return {"status": "verified", "message": "OTP verified successfully."}


@router.post("/register/complete")
@limiter.limit("10/minute", key_func=get_auth_key)
async def register_complete(
    request: Request,
    body: RegisterCompleteRequest,
    ctx: AuthContext = Depends(authorize(require_active=False)),
):
    """
    Complete registration in one call.
    Authenticated with temporary Firebase credentials.
    Verifies OTP → sets permanent Firebase password → registers device → activates account.
    """
    from app.services.registration_pipeline_service import RegistrationPipelineService

    pipeline = RegistrationPipelineService()
    result = await pipeline.complete_registration(
        current_user=ctx,
        otp=body.otp,
        password=body.password,
        device_data=body.device_info.model_dump(),
    )
    return {"status": "success", "message": result["message"]}


@router.post("/logout")
async def logout(
    ctx: AuthContext = Depends(authorize()),
    all_units: bool = False,
):
    """Revoke access at logout, not just on the client.

    By default only the active institution's `users` row is stamped. Multi-unit
    users keep their other units' sessions; pass `?all_units=true` for an
    explicit global logout, which stamps every row for the UID and revokes
    Firebase refresh tokens. Single-unit users keep the legacy global revocation.
    """
    from datetime import UTC, datetime

    from app.core.tenancy.context import (
        TenantContext,
        clear_tenant_context,
        get_tenant_context,
        set_tenant_context,
        system_context,
    )
    from app.repositories.user_repository import UserRepository

    revoked_at = datetime.now(UTC).replace(tzinfo=None)
    repo = UserRepository()
    global_logout = all_units or not ctx.organization_id
    if global_logout:
        rows = []
        try:
            with system_context("logout"):
                rows = await repo.get_users_by_firebase_uid(ctx.uid)
        except Exception:
            rows = []
        pairs = [
            (row.id, str(row.institution_id))
            for row in rows
            if isinstance(rows, list) and getattr(row, "institution_id", None)
        ] or [(ctx.user_id, ctx.institution_id)]
        previous = get_tenant_context()
        for target_id, institution_id in pairs:
            if institution_id:
                set_tenant_context(TenantContext(tenant_id=institution_id))
            try:
                await repo.update_user(target_id, {"permission_revoked_at": revoked_at})
            finally:
                set_tenant_context(previous)
    else:
        await repo.update_user(ctx.user_id, {"permission_revoked_at": revoked_at})

    if global_logout and ctx.uid:
        try:
            await _revoke_firebase_refresh_tokens(ctx.uid)
        except Exception as exc:  # emulator/offline: the stamp still revokes
            logger.warning("Firebase refresh-token revocation failed for %s: %s", ctx.user_id, exc)

    await AuditService.log_action(
        actor_id=ctx.user_id,
        action_type="LOGOUT",
        resource="AUTH",
        resource_id=ctx.user_id,
        details={
            "message": "User initiated logout",
            "revoked_at": revoked_at.isoformat(),
            "all_units": global_logout,
        },
    )
    return {"success": True, "message": "Successfully logged out"}


from pydantic import BaseModel


class CheckAccountRequest(BaseModel):
    email: str


@router.post("/check-account")
@auth_limiter.limit("30/minute", key_func=get_auth_key)
@limiter.limit("10/minute", key_func=get_ip_key)
async def check_account(request: Request, body: CheckAccountRequest):
    """Lightweight registration check - whether the email has an active account.

    Scoped to the tenant the request's hostname belongs to. Without that
    scope this endpoint is an enumeration oracle: an unauthenticated caller
    could confirm whether any user of any tenant is registered, and school
    email addresses are guessable from the school domain plus a roll number.
    """
    from sqlalchemy import func, select

    from app.core.database import get_session_factory
    from app.core.tenancy.context import system_context
    from app.core.tenancy.host import resolve_host_from_request, tenant_from_request
    from app.models.institution import Institution
    from app.models.user import User

    email = body.email.strip().lower()
    host = await resolve_host_from_request(request)

    if host.institution_id:
        institution_id = host.institution_id
    elif host.organization_id:
        # Org portal: scope the answer strictly to active institutions of this org.
        with system_context("check-account-org"):
            factory = get_session_factory()
            async with factory() as session:
                inst_ids = (
                    await session.execute(
                        select(Institution.id).where(
                            Institution.organization_id == host.organization_id,
                            Institution.status == "active",
                        )
                    )
                ).scalars().all()
                if not inst_ids:
                    return {"registered": False, "email": email, "scoped": True}
                found = (
                    await session.execute(
                        select(User.id).where(
                            User.institution_id.in_(inst_ids),
                            func.lower(User.email) == email,
                            User.is_active.is_(True),
                        )
                    )
                ).first()
        return {"registered": found is not None, "email": email, "scoped": True}

    # Legacy institution-host path. No hostname, no tenant, no answer.
    institution_id = await tenant_from_request(request)
    if not institution_id:
        return {"registered": False, "email": email, "scoped": False}

    factory = get_session_factory()
    async with factory() as session:
        stmt = scope_select(select(User), User).where(
            User.email == email,
            User.is_active.is_(True),
            User.institution_id == institution_id,
        )
        result = await session.execute(stmt)
        user = result.scalar_one_or_none()

    return {"registered": user is not None, "email": email, "scoped": True}


# ── No session-list/revoke stubs ─────────────────────────────────────────
# Firebase ID tokens are stateless and cannot be enumerated or individually
# deleted. The two former 501 endpoints pretended otherwise. Real revocation
# is the server-side stamp written by /logout and enforced by authorize();
# callers should use that instead.


class ChangePasswordRequest(BaseModel):
    new_password: str = Field(..., min_length=6, max_length=128)


@router.post("/change-password")
async def change_password(
    body: ChangePasswordRequest,
    ctx: AuthContext = Depends(authorize()),
):
    """Set a new password and clear the forced first-login flag."""
    import anyio
    from firebase_admin import auth as firebase_auth

    from app.core.database import get_session_factory
    from app.core.tenancy.versioning import bump_entitlement_version
    from app.models.user import User

    if not ctx.uid:
        raise HTTPException(status_code=400, detail={"error_code": "INVALID_USER"})

    await anyio.to_thread.run_sync(
        lambda: firebase_auth.update_user(ctx.uid, password=body.new_password)
    )

    factory = get_session_factory()
    async with factory() as session:
        # update all rows for this firebase uid
        from sqlalchemy import select

        from app.core.tenancy.context import TenantContext, get_tenant_context, set_tenant_context
        rows = (await session.execute(
            select(User).where(User.firebase_uid == ctx.uid)
        )).scalars().all()
        for u in rows:
            u.first_login_completed = True
        tid = ctx.institution_id
        if tid:
            await bump_entitlement_version(session, tid)
        await session.commit()
    return {"success": True, "message": "Password changed"}
