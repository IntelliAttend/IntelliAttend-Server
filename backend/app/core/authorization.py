"""
Unified Authorization — RBAC + ABAC hybrid.

Single entry point for all access control:
  - Firebase token verification
  - Role-based permission checking
  - Attribute-based scope injection (ABAC)
  - Query-level data scoping

Replaces: role_checker, require_permission, verify_clearance_axis

Usage in routes:
    @router.get("/")
    async def list_items(ctx: AuthContext = Depends(authorize())):
        scope = ScopeBuilder.for_user(ctx)
        return service.list(scope)

    @router.post("/", dependencies=[Depends(authorize(permissions=[Permission.SESSION_CREATE]))])
    async def create_item(ctx: AuthContext = Depends(authorize())):
        ...

Usage in repositories:
    query = select(AttendanceRecord)
    query = ScopeBuilder.apply_to_query(query, ctx, AttendanceRecord)
"""

import logging
import os
from collections.abc import Callable
from typing import Any

from fastapi import Depends, HTTPException, Request, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from firebase_admin import auth as firebase_auth
from pydantic import BaseModel, Field
from sqlalchemy import Select, select

from app.core.config import settings
from app.core.constants import UserRole
from app.core.rbac.permissions import Permission
from app.core.rbac.policies import ROLE_PERMISSIONS
from app.core.tenancy.repository import scope_select

logger = logging.getLogger(__name__)

_REVOCATION_CACHE: dict[str, float] = {}

# auto_error=False: the admin SPA authenticates with the httpOnly
# `ia_session` cookie (set by POST /auth/session) and only falls back to a
# Bearer header when it has one in memory. Mobile/API clients keep using
# Bearer exactly as before.
security_scheme = HTTPBearer(auto_error=False)

SESSION_COOKIE = "ia_session"


# ═══════════════════════════════════════════════════════════════════════════
# AuthContext — the single object passed to all route handlers
# ═══════════════════════════════════════════════════════════════════════════


class AuthContext(BaseModel):
    """User identity + authorization attributes for the current request."""

    uid: str
    user_id: str
    email: str
    name: str
    role: str
    institution_id: str | None = None
    department_id: str | None = None
    section_id: str | None = None
    room_id: str | None = None
    #: The board's own user id, for a classroom board. Mirrors what the old
    #: UserProfile exposed, so the routes that read it keep working.
    board_id: str | None = None
    assigned_class_ids: list[str] = Field(default_factory=list)
    permissions: list[str] = Field(default_factory=list)
    #: Reach of the effective role, resolved from the institution's own role
    #: definitions. None means "use the legacy role-based mapping".
    scope_class: str | None = None
    #: Capability persona, resolved from the institution's own role definition
    #: when one exists (e.g. "exam_cell"). None means "derive from role".
    persona: str | None = None
    auth_status: str = "active"
    #: Firebase ``auth_time`` (Unix seconds) of the last interactive
    #: authentication. Used for recent-authentication checks (e.g. reopening a
    #: submitted paper). Never derived from ``iat``.
    auth_time: int | None = None

    model_config = {"from_attributes": True}


# ═══════════════════════════════════════════════════════════════════════════
# ScopeBuilder — maps role to query filter attributes (ABAC)
# ═══════════════════════════════════════════════════════════════════════════


class ScopeFilter(BaseModel):
    """Declarative scope filter for SQLAlchemy queries."""

    institution_id: str | None = None
    department_id: str | None = None
    class_section_id: str | None = None
    class_section_ids: list[str] = Field(default_factory=list)
    student_id: str | None = None
    room_id: str | None = None


class ScopeBuilder:
    """Builds scope filters from AuthContext based on role."""

    @staticmethod
    def for_user(ctx: AuthContext) -> ScopeFilter:
        """Map user role and attributes to a ScopeFilter."""
        if ctx.role in UserRole.GLOBAL_SCOPED:
            # super_admin: no filters — full access
            return ScopeFilter()

        # A super-admin-defined role decides its own reach. This is what lets
        # institutions invent roles ("Vice Principal", "Exam Coordinator")
        # without a code change.
        if ctx.scope_class == "institution":
            return ScopeFilter(institution_id=ctx.institution_id)
        if ctx.scope_class == "department":
            return ScopeFilter(
                institution_id=ctx.institution_id, department_id=ctx.department_id
            )
        if ctx.scope_class == "class":
            return ScopeFilter(
                institution_id=ctx.institution_id,
                department_id=ctx.department_id,
                class_section_ids=ctx.assigned_class_ids,
            )
        if ctx.scope_class == "self":
            return ScopeFilter(
                institution_id=ctx.institution_id, student_id=ctx.user_id
            )
        if ctx.scope_class == "campus":
            return ScopeFilter(institution_id=ctx.institution_id)

        if ctx.role in UserRole.INSTITUTION_SCOPED:
            # principal, admin: scoped to institution
            return ScopeFilter(institution_id=ctx.institution_id)

        if ctx.role in UserRole.DEPARTMENT_SCOPED:
            # hod: scoped to department
            return ScopeFilter(
                institution_id=ctx.institution_id,
                department_id=ctx.department_id,
            )

        if ctx.role in UserRole.CLASS_SCOPED:
            # faculty: scoped to assigned classes
            return ScopeFilter(
                institution_id=ctx.institution_id,
                department_id=ctx.department_id,
                class_section_ids=ctx.assigned_class_ids,
            )

        if ctx.role == UserRole.STUDENT:
            # student: own records only
            return ScopeFilter(
                institution_id=ctx.institution_id,
                department_id=ctx.department_id,
                student_id=ctx.user_id,
            )

        if ctx.role == UserRole.BOARD:
            # board: scoped to its room
            return ScopeFilter(
                institution_id=ctx.institution_id,
                room_id=ctx.room_id,  # actual room from BoardProfile
            )

        if ctx.role == UserRole.WATCHMAN:
            # watchman: perimeter operations only (no data scope)
            return ScopeFilter(institution_id=ctx.institution_id)

        if ctx.role == UserRole.INSTITUTION_ADMIN:
            # infra admin: institution-wide infrastructure
            return ScopeFilter(institution_id=ctx.institution_id)

        # Unknown role: deny all
        return ScopeFilter(institution_id="__DENY__")

    @staticmethod
    def apply_to_query(
        query: Select,
        ctx: AuthContext,
        model: type[Any],
    ) -> Select:
        """Inject WHERE clauses into a SQLAlchemy select query based on user scope.

        This is the core ABAC enforcement — every query automatically gets
        the correct scope filters applied based on the user's role and attributes.

        Supported model columns (checked via hasattr):
          - institution_id
          - department_id
          - class_section_id / section_id
          - student_id / user_id
          - room_id
        """
        scope = ScopeBuilder.for_user(ctx)

        # Deny-all filter for unknown roles
        if scope.institution_id == "__DENY__":
            return query.where(model.id == None)  # noqa: E711 — intentional always-false

        # Institution scope (applied to all roles except super_admin)
        if scope.institution_id and hasattr(model, "institution_id"):
            query = query.where(model.institution_id == scope.institution_id)

        # Department scope
        if scope.department_id and hasattr(model, "department_id"):
            query = query.where(model.department_id == scope.department_id)

        # Class section scope (faculty: only assigned classes)
        if scope.class_section_ids and hasattr(model, "class_section_id"):
            query = query.where(model.class_section_id.in_(scope.class_section_ids))
        elif scope.class_section_ids and hasattr(model, "section_id"):
            query = query.where(model.section_id.in_(scope.class_section_ids))

        # Student scope (own records only)
        if scope.student_id:
            if hasattr(model, "student_id"):
                query = query.where(model.student_id == scope.student_id)
            elif hasattr(model, "user_id"):
                query = query.where(model.user_id == scope.student_id)

        # Room scope (board)
        if scope.room_id and hasattr(model, "room_id"):
            query = query.where(model.room_id == scope.room_id)

        return query


# ═══════════════════════════════════════════════════════════════════════════
# authorize() — single dependency factory for all routes
# ═══════════════════════════════════════════════════════════════════════════


async def _authorize_api_token(
    request: Request, plaintext: str, permissions: list[Permission] | None
) -> AuthContext:
    """Authenticate a scoped platform-issued API token."""
    from app.core.database import get_session_factory
    from app.core.tenancy.context import TenantContext, set_tenant_context
    from app.core.tenancy.errors import TenantSuspendedError
    from app.core.tenancy.lifecycle_gate import assert_tenant_live
    from app.modules.platform.tokens_service import resolve_token_access

    factory = get_session_factory()
    async with factory() as session:
        info = await resolve_token_access(session, plaintext)
        if info is not None:
            # An ita_ token is an actor for one campus. It must obey that
            # campus's lifecycle just like a Firebase user does.
            try:
                await assert_tenant_live(info["institution_id"], session=session)
            except TenantSuspendedError as exc:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"error_code": "TENANT_SUSPENDED", "message": str(exc)},
                ) from exc
    if info is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error_code": "API_TOKEN_INVALID"},
        )
    ctx = AuthContext(
        uid=info["token_id"], user_id=info["token_id"],
        email="", name="API Token", role="api_token",
        institution_id=info["institution_id"],
        permissions=info["permissions"],
        scope_class=info["scope_class"],
    )
    set_tenant_context(TenantContext(
        tenant_id=info["institution_id"], status="active",
        role="api_token", user_id=info["token_id"], modules=info["modules"],
    ))
    if permissions:
        missing = [p.value for p in permissions if p.value not in ctx.permissions]
        if missing:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error_code": "INSUFFICIENT_PERMISSIONS", "missing": missing},
            )
    request.state.user_id = ctx.user_id
    request.state.user_role = ctx.role
    request.state.user_institution_id = ctx.institution_id
    return ctx


def authorize(
    permissions: list[Permission] | None = None,
    require_active: bool = True,
    platform_admin: bool = False,
    any_of: bool = False,
) -> Callable:
    """Unified authorization dependency.

    Args:
        permissions: Optional list of required permissions. If specified,
                     the user's role must have ALL listed permissions.
        require_active: If True (default), requires auth_status == "active".
                        Set to False for onboarding/registration routes.

    Returns:
        FastAPI dependency that yields AuthContext on success.

    Usage:
        @router.get("/")
        async def list(ctx: AuthContext = Depends(authorize())):
            ...

        @router.post("/",
            dependencies=[Depends(authorize(permissions=[Permission.SESSION_CREATE]))])
        async def create(ctx: AuthContext = Depends(authorize())):
            ...
    """

    async def dependency(
        request: Request,
        credentials: HTTPAuthorizationCredentials | None = Security(security_scheme),
    ) -> AuthContext:
        token = credentials.credentials if credentials else ""
        via_cookie = False
        if not token:
            token = request.cookies.get(SESSION_COOKIE, "")
            via_cookie = bool(token)
        if not token:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Not authenticated",
            )
        if via_cookie and request.method not in ("GET", "HEAD", "OPTIONS"):
            # CSRF guard for cookie auth: a cross-site simple request cannot
            # set custom headers, so requiring one proves same-origin intent.
            # The SPA's apiClient sends X-IA-Session on every request.
            if request.headers.get("x-ia-session") != "1":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"error_code": "CSRF_HEADER_REQUIRED"},
                )

        # API tokens are actors too: a scoped, revocable identity issued by the
        # super admin for integrations. They never touch Firebase.
        if token.startswith("ita_"):
            return await _authorize_api_token(request, token, permissions)

        # Step 1: Verify Firebase ID token
        try:
            decoded = await _verify_firebase_token(token)
        except HTTPException:
            raise
        except Exception as exc:
            logger.error("Token verification failed: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired token",
            )

        uid: str = decoded.get("uid", "")
        if not uid:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token missing UID",
            )

        # Step 1b: platform identity (company operators only). Resolved from
        # `platform_admins` — never from `users` — so school data cannot name a
        # super admin. Claim `platform_admin` must be present AND the row must
        # be active. No tenant context exists for these requests (I5).
        operator = None
        from_claim = bool(decoded.get("platform_admin"))
        if from_claim:
            from app.core.tenancy.platform_auth import resolve_platform_admin

            operator = await resolve_platform_admin(uid)
            if operator is None:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"error_code": "PLATFORM_REQUIRED"},
                )
        elif (
            settings.ENVIRONMENT.lower() in {"development", "local", "dev"}
            and request.url.path.startswith("/api/v1/platform")
        ):
            # Local dev has a placeholder Firebase service account, so the
            # `platform_admin` custom claim cannot be issued. A verified
            # Firebase UID that matches an active platform_admins row is the
            # dev-only equivalent. School `users` are never consulted here,
            # and the lookup only runs for platform routes: school-side
            # requests never need it, so they keep the exact authorize path
            # production uses (and tests that stub get_session_factory for
            # their own endpoint are not disturbed by this lookup).
            from sqlalchemy.exc import OperationalError, ProgrammingError

            from app.core.database import get_session_factory
            from app.models.platform_admin import PlatformAdmin

            factory = get_session_factory()
            try:
                async with factory() as session:
                    operator = (
                        await session.execute(
                            select(PlatformAdmin).where(
                                PlatformAdmin.firebase_uid == uid,
                                PlatformAdmin.status == "active",
                            )
                        )
                    ).scalar_one_or_none()
            except (OperationalError, ProgrammingError):
                # Dev/test databases may not create `platform_admins` at all
                # (e.g. the in-memory SQLite suite). Without the table no
                # platform operator can exist, so treat it as "not found" and
                # fall through to the normal school-user path instead of
                # failing every dev-env request.
                operator = None
        if operator is not None:
            # Second factor is a production gate on a real platform token. The
            # dev fallback exists precisely because the local placeholder
            # service account cannot issue the claim (or an MFA claim), so it
            # must not be held to the production MFA requirement.
            # The enroll endpoint itself must stay reachable, or a
            # non-enrolled operator can never enroll (deadlock).
            is_enroll_path = request.url.path == "/api/v1/platform/me/mfa/enroll"
            if (
                from_claim
                and settings.PLATFORM_REQUIRE_MFA
                and not is_enroll_path
                and not bool(getattr(operator, "mfa_enrolled", False))
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"error_code": "MFA_REQUIRED"},
                )
            platform_ctx = await _build_platform_context(operator, decoded)
            request.state.user_id = platform_ctx.user_id
            request.state.user_role = platform_ctx.role
            request.state.user_institution_id = None
            request.state.user_department_id = None
            # The platform exemption is carried to PostgreSQL by the session
            # hook, which reads the tenant context directly. Setting an
            # explicit platform context (no tenant id) is what makes the hook
            # set `app.current_platform = 'true'`; without it RLS hides every
            # row from the console in production.
            from app.core.tenancy.context import set_platform_context

            set_platform_context(user_id=platform_ctx.user_id)
            return platform_ctx

        # Step 2: Look up user in PostgreSQL by firebase_uid only.
        # Email lookup exists solely to link a never-linked account: it fires
        # only when the row's firebase_uid is still NULL, and the tenant comes
        # from the row — never from the email domain. Roll-number fallback is
        # deleted (cross-tenant impersonation vector, MULTITENANCY.md I4).
        from app.repositories.user_repository import UserRepository

        repo = UserRepository()
        # The tenant binding is derived from the user row, but RLS already
        # hides that row without a context. Bootstrap the identity under the
        # platform exemption, then bind the request normally below.
        from app.core.tenancy.context import system_context

        with system_context("authorize"):
            user = await repo.get_user_by_firebase_uid(uid)

            if not user:
                email = decoded.get("email")
                if email:
                    candidate = await repo.get_user_by_email(email)
                    if candidate is not None and not getattr(candidate, "firebase_uid", None):
                        user = candidate
                        logger.warning(
                            "Linking unlinked account email=%s uid=%s (one-time backfill)",
                            email,
                            uid,
                        )

        if not user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User profile not found. Please complete registration.",
            )

        # Immediate authority revocation. A token minted before the stamp is
        # refused on its very next request — including WebSocket upgrades that
        # go through this path. No waiting for natural token expiry.
        revoked = getattr(user, "permission_revoked_at", None)
        if revoked is not None:
            # The stamp is authoritative. Comparing it to the token's iat is
            # unreliable (the Auth emulator reports local time as epoch), and
            # a revoked token must fail closed. A successful fresh sign-in
            # clears this stamp in AuthService.verify_session.
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error_code": "AUTHORITY_REVOKED"},
            )

        # Backfill firebase_uid if missing
        if not user.firebase_uid and uid:
            with system_context("authorize-backfill"):
                await repo.backfill_firebase_uid(user.id, uid)

        # Tenancy choke point (MULTITENANCY.md D6/D7): bind the request to the
        # user's institution. Claim-vs-row mismatch and suspended tenants
        # fail closed before any product query is issued. Sets TenantContext
        # for repository helpers + RLS plumbing.
        from app.core.tenancy.context import (
            TenantContext,
            resolve_tenant_context,
            set_tenant_context,
        )
        from app.core.tenancy.errors import TenantMismatchError, TenantSuspendedError

        # resolve_tenant_context() reads the institution and its module rows.
        # RLS must see the user's tenant before that query, otherwise every
        # module appears disabled and the request fails closed with 403.
        set_tenant_context(
            TenantContext(
                tenant_id=str(user.institution_id),
                user_id=getattr(user, "id", "") or "",
                role=getattr(user, "role", "") or "",
            )
        )
        try:
            tenant_context = await resolve_tenant_context(user, decoded)
        except TenantMismatchError:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "TENANT_MISMATCH",
                    "message": "Token tenant does not match the user record.",
                },
            ) from None
        except TenantSuspendedError:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "TENANT_SUSPENDED",
                    "message": "This institution is suspended — access denied.",
                },
            ) from None
        set_tenant_context(tenant_context)

        # Step 3: Auth status check
        if require_active:
            if user.auth_status != "active":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": "ACCOUNT_INACTIVE",
                        "message": f"Account is not active (status: {user.auth_status}).",
                    },
                )
            if user.deleted_at is not None or not user.is_active:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": "ACCOUNT_DISABLED",
                        "message": "This account has been disabled or deleted.",
                    },
                )

        # Step 4: Build AuthContext with role-specific enrichment
        ctx = await _build_auth_context(user, decoded)

        # Step 4b (tenancy choke point): bind the request to the institution.
        # Enforces claim-vs-row match, active-institution status, and loads
        # the entitlement snapshot. Failures map to D7 responses before any
        # product query is issued. Sets the TenantContext + RLS context vars.
        #
        # The tenant context is resolved once here and the result reused -
        # it used to be resolved twice, which cost a second round trip and
        # a second copy of the same failure handling.
        from app.core.tenancy.context import get_tenant_context, set_tenant_context

        resolved_context = get_tenant_context()
        if resolved_context is not None and resolved_context.tenant_id:
            set_tenant_context(resolved_context)

        # Step 4c: resolve what this person may do here.
        #
        # The permission list is no longer a static projection of the role
        # name: it is the answer to "who may do what in THIS campus" - the
        # roles they hold, what those roles grant, what this campus bought,
        # and their own exceptions. An institution that has not defined its
        # own roles gets the platform's static map, so behaviour is
        # unchanged until it does.
        ctx.permissions = await _resolve_permissions(user, tenant_context, ctx.permissions, ctx)

        # Step 5: Permission check. any_of=True is an explicit fallback for
        # tenants whose role matrix predates a newer, narrower permission.
        if permissions:
            present = [p for p in permissions if p.value in ctx.permissions]
            denied = not present if any_of else len(present) != len(permissions)
            if denied:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": "INSUFFICIENT_PERMISSIONS",
                        "message": f"Missing required permissions: {[p.value for p in permissions]}",
                    },
                )

        # Attach to request state, for the observability and audit layers.
        request.state.user_id = ctx.user_id
        request.state.user_role = ctx.role
        request.state.user_institution_id = ctx.institution_id
        request.state.user_department_id = ctx.department_id

        # Platform-admin gate at the dependency level (defence in depth).
        # A school user must never reach a platform route, even if a future
        # handler forgets to call service.require_super_admin(ctx). When this
        # dependency is requested with platform_admin=True, any non-platform
        # identity is refused here, before the handler runs.
        if platform_admin and (ctx.role != "super_admin" or ctx.institution_id is not None):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error_code": "PLATFORM_REQUIRED"},
            )

        # No RLS context is set here on purpose. The session hook
        # (`app/core/tenant_session.py`) reads the tenant context itself and
        # sets `app.current_institution_id` on every transaction, so a
        # service cannot forget to do it. A second, parallel mechanism would
        # only create a way for the two to disagree.

        return ctx

    return dependency


def require_any_permission(*permissions: Permission):
    """Dependency: allow when the resolved permission set contains ANY of these.

    Unlike ``authorize(permissions=[...])`` (all-of), this backs the broad
    admin route families where several roles legitimately hold one of a set
    of permissions, and tenant-defined roles must be honoured. The check runs
    against the resolved ``AuthContext.permissions`` (institution roles,
    grants and module ceiling), never against the legacy role name.
    """
    wanted = {p.value for p in permissions}

    async def dependency(ctx: AuthContext = Depends(authorize())) -> AuthContext:
        if not wanted.intersection(ctx.permissions):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "INSUFFICIENT_PERMISSIONS",
                    "message": f"Requires any of: {sorted(wanted)}",
                },
            )
        return ctx

    return dependency


# ═══════════════════════════════════════════════════════════════════════════
# Internal helpers
# ═══════════════════════════════════════════════════════════════════════════


async def _build_platform_context(platform_admin: Any, decoded: dict) -> AuthContext:
    """Build AuthContext from a platform operator row (no institution)."""
    return AuthContext(
        uid=decoded.get("uid", ""),
        user_id=platform_admin.id,
        email=platform_admin.email,
        name=platform_admin.name,
        role="super_admin",
        institution_id=None,
        department_id=None,
        auth_status=platform_admin.status,
        permissions=[],
        auth_time=_auth_time_of(decoded),
    )


async def _resolve_permissions(
    user: Any,
    tenant_context: Any,
    fallback: list[str],
    ctx: AuthContext | None = None,
) -> list[str]:
    """What this person may do here, as a list of permission strings.

    The static role map is the platform's default: the right answer for a
    tenant that has not defined its own roles, and for a platform operator
    who runs context-free.

    Once a tenant DOES define its own roles, the static map is only a
    fallback - and a dangerous one, because it is usually **broader** than
    the tenant's own configuration. A tenant that narrowed "faculty" to
    attendance marking only would, on a resolver failure, get the
    platform's full faculty permission set instead.

    So: an exception in the resolver **denies** rather than falls back.
    A person gets fewer permissions until the resolver works again, which
    is recoverable; they get more permissions because a database blipped,
    which is not.

    The narrow, legitimate fallback - a tenant with no custom role rows -
    is decided by a *successful* query inside the resolver, never by an
    exception.
    """
    if tenant_context is None or not getattr(tenant_context, "tenant_id", ""):
        # No tenant on the stack: a platform operator. The static map is
        # the right answer.
        return fallback

    try:
        from app.core.database import get_session_factory
        from app.core.tenancy.access import resolve_access

        factory = get_session_factory()
        async with factory() as session:
            access = await resolve_access(
                user_id=user.id,
                role=user.role,
                institution_id=tenant_context.tenant_id,
                modules=frozenset(str(m) for m in getattr(tenant_context, "modules", ())),
                session=session,
            )
        if ctx is not None and access.roles:
            ctx.scope_class = access.roles[0].scope_class
            # The resolved institution role is the authority, so its persona
            # (e.g. "exam_cell") drives persona capabilities — not the legacy
            # users.role. Left None when the tenant has not defined its own
            # roles, so legacy behaviour is unchanged.
            first_role = access.roles[0].role_key
            if first_role:
                ctx.persona = first_role
        return sorted(access.permissions)
    except Exception:
        # Fail closed. A resolver failure must never widen access.
        logger.exception(
            "could not resolve access for user=%s; DENYING all permissions "
            "until the resolver recovers",
            getattr(user, "id", None),
        )
        return []


def _auth_time_of(decoded: dict[str, Any]) -> int | None:
    """The verified Firebase ``auth_time`` claim as an int.

    Deliberately does **not** fall back to ``iat``: token issue time changes on
    every refresh and must never stand in for a real recent authentication.
    """

    raw = decoded.get("auth_time")
    if raw is None:
        return None
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        return None


async def _build_auth_context(user: Any, decoded: dict) -> AuthContext:
    """Build AuthContext from DB user + Firebase decoded token."""
    from app.core.database import get_session_factory

    factory = get_session_factory()

    ctx = AuthContext(
        uid=decoded.get("uid", ""),
        user_id=user.id,
        email=user.email,
        name=user.name,
        role=user.role,
        institution_id=user.institution_id,
        department_id=getattr(user, "department_id", None),
        auth_status=user.auth_status or "active",
        permissions=[p.value for p in ROLE_PERMISSIONS.get(user.role, [])],
        auth_time=_auth_time_of(decoded),
    )

    # Role-specific enrichment
    if user.role == UserRole.STUDENT:
        async with factory() as session:
            from sqlalchemy import select

            from app.models.student_profile import StudentProfile

            result = await session.execute(
                scope_select(select(StudentProfile), StudentProfile).where(
                    StudentProfile.user_id == user.id
                )
            )
            sp = result.scalar_one_or_none()
            if sp:
                ctx.section_id = sp.section_id
                if sp.department_id:
                    ctx.department_id = sp.department_id

    elif user.role in (UserRole.FACULTY, UserRole.HOD, UserRole.PRINCIPAL):
        async with factory() as session:
            from sqlalchemy import select

            from app.models.faculty_allocation import FacultyAllocation
            from app.models.faculty_profile import FacultyProfile

            result = await session.execute(
                scope_select(select(FacultyProfile), FacultyProfile).where(
                    FacultyProfile.user_id == user.id
                )
            )
            fp = result.scalar_one_or_none()
            if fp and fp.department_id:
                ctx.department_id = fp.department_id

            result = await session.execute(
                scope_select(select(FacultyAllocation.section_id), FacultyAllocation).where(
                    FacultyAllocation.faculty_id == user.id
                )
            )
            ctx.assigned_class_ids = [row[0] for row in result.all()]

    elif user.role == UserRole.BOARD:
        async with factory() as session:
            from sqlalchemy import select

            from app.models.board_profile import BoardProfile

            result = await session.execute(
                scope_select(select(BoardProfile), BoardProfile).where(
                    BoardProfile.user_id == user.id
                )
            )
            bp = result.scalar_one_or_none()
            if bp and bp.room_id:
                ctx.room_id = bp.room_id
                ctx.board_id = user.id

    return ctx


async def _verify_firebase_token(token: str) -> dict[str, Any]:
    """Verify Firebase ID token in a thread pool (SDK is synchronous)."""
    import anyio

    try:
        # check_revoked makes Firebase-side sign-out/password changes usable,
        # but the Auth emulator implements neither revocation nor real signing;
        # the server-side stamp still revokes tokens there. Clock skew is the
        # institution's own setting (from school-dev).
        from app.core.config import settings

        emulator = bool(
            os.getenv("FIREBASE_AUTH_EMULATOR_HOST") or settings.FIREBASE_AUTH_EMULATOR_HOST
        )
        if emulator:
            return await anyio.to_thread.run_sync(firebase_auth.verify_id_token, token)
        return await anyio.to_thread.run_sync(
            lambda: firebase_auth.verify_id_token(
                token,
                check_revoked=True,
                clock_skew_seconds=settings.FIREBASE_CLOCK_SKEW_SECONDS,
            )
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid Firebase token: {exc}",
        )
    except firebase_auth.ExpiredIdTokenError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Firebase token has expired",
        )
    except firebase_auth.RevokedIdTokenError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Firebase token has been revoked",
        )
    except firebase_auth.UserDisabledError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account has been disabled",
        )
    except Exception as exc:  # noqa: BLE001 - identity provider outage must fail closed
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Identity provider unavailable",
        ) from exc
