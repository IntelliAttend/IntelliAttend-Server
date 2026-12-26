"""What a person may do, in this campus.

The rules under test:

* a role grants what the institution says it grants;
* the module ceiling holds - an unbought module cannot be granted, whoever
  holds the role;
* a withhold always applies, and a grant never exceeds the ceiling;
* a person may hold several roles, and the grants add up;
* an institution that has defined no roles behaves exactly as before.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.rbac.permissions import PERMISSION_MODULE, Permission
from app.core.rbac.scope_class import ScopeClass
from app.core.tenancy.access import module_ceiling, resolve_access
from app.core.tenancy.entitlements import Module

pytestmark = pytest.mark.postgres


# ── the module ceiling ───────────────────────────────────────────────────


def test_the_ceiling_is_the_bought_modules() -> None:
    """A permission whose module was not bought cannot be granted."""
    bought = frozenset({str(Module.ATTENDANCE_CORE)})
    ceiling = module_ceiling(bought)
    assert Permission.SESSION_CREATE.value in ceiling
    assert Permission.FEE_MANAGE.value not in ceiling
    assert Permission.ADMISSION_APPROVE.value not in ceiling


def test_the_ceiling_covers_every_permission() -> None:
    """Every permission belongs to a module, so the ceiling is total."""
    every = frozenset(str(m) for m in Module)
    assert len(module_ceiling(every)) == len(PERMISSION_MODULE)


def test_a_permission_outside_the_ceiling_is_never_granted() -> None:
    """The ceiling is a ceiling, not a hint."""
    for permission, module in PERMISSION_MODULE.items():
        if module in {str(Module.ATTENDANCE_CORE)}:
            continue
        assert permission.value not in module_ceiling(
            frozenset({str(Module.ATTENDANCE_CORE)})
        )


# ── the resolver ─────────────────────────────────────────────────────────


async def _make_institution(session, slug: str) -> str:
    from app.models.institution import Institution
    from app.models.organization import Organization

    org_id = f"org_{slug}"[:64]
    if await session.get(Organization, org_id) is None:
        session.add(
            Organization(
                id=org_id,
                name=f"Test Org {slug}",
                slug=f"org-{slug}"[:100],
                status="active",
            )
        )
        await session.flush()
    inst = Institution(
        id=slug, slug=slug, name=f"Test {slug}", timezone="UTC", status="active",
        organization_id=org_id,
    )
    session.add(inst)
    await session.flush()
    return slug


async def _make_user(session, institution_id: str, user_id: str, role: str) -> None:
    from app.models.user import User

    session.add(
        User(
            id=user_id,
            institution_id=institution_id,
            email=f"{user_id}@test.local",
            role=role,
            name=user_id,
            auth_status="active",
            is_active=True,
        )
    )
    await session.flush()


async def _grant(session, institution_id: str, role_key: str, *permissions: str) -> None:
    from app.models.institution_role import InstitutionRolePermission

    for permission in permissions:
        session.add(
            InstitutionRolePermission(
                institution_id=institution_id,
                role_key=role_key,
                permission=permission,
                allowed=True,
            )
        )
    await session.flush()


async def _assign(
    session,
    institution_id: str,
    user_id: str,
    role_key: str,
    *,
    scope_type: str | None = None,
    scope_id: str | None = None,
) -> None:
    from app.models.institution_role import UserRole

    session.add(
        UserRole(
            id=f"ur_{user_id}_{role_key}"[:40],
            user_id=user_id,
            institution_id=institution_id,
            role_key=role_key,
            scope_type=scope_type,
            scope_id=scope_id,
        )
    )
    await session.flush()


async def _resolve(session, user_id: str, role: str, institution_id: str, modules):
    return await resolve_access(
        user_id=user_id,
        role=role,
        institution_id=institution_id,
        modules=frozenset(str(m) for m in modules),
        session=session,
    )


@pytest.mark.asyncio
async def test_a_role_grants_what_the_institution_says(pg_async_session):
    """The institution's configuration decides, not the platform's map."""
    from app.models.institution_role import InstitutionRole

    slug = await _make_institution(pg_async_session, "rls-campus-a")
    await _make_user(pg_async_session, slug, "u_dean", "admin")
    pg_async_session.add(
        InstitutionRole(
            institution_id=slug,
            role_key="dean",
            name="Dean",
            scope_class=str(ScopeClass.DEPARTMENT),
            is_system=False,
        )
    )
    await _grant(pg_async_session, slug, "dean", Permission.FEE_MANAGE.value)
    await _assign(pg_async_session, slug, "u_dean", "dean")
    await pg_async_session.commit()

    access = await _resolve(
        pg_async_session,
        "u_dean",
        "admin",
        slug,
        {Module.ATTENDANCE_CORE, Module.FEES},
    )
    assert Permission.FEE_MANAGE.value in access.permissions
    # An "admin" would normally hold far more; the institution's own role
    # configuration is what counts.
    assert Permission.USER_DELETE.value not in access.permissions
    assert access.from_static_map is False
    assert "dean" in access.role_keys


@pytest.mark.asyncio
async def test_the_ceiling_holds_even_with_an_explicit_grant(pg_async_session):
    """A grant cannot buy what the campus did not buy."""
    from app.models.institution_role import InstitutionRole

    slug = await _make_institution(pg_async_session, "rls-campus-b")
    await _make_user(pg_async_session, slug, "u_principal", "principal")
    pg_async_session.add(
        InstitutionRole(
            institution_id=slug,
            role_key="principal",
            name="Principal",
            scope_class=str(ScopeClass.INSTITUTION),
            is_system=True,
        )
    )
    await _grant(pg_async_session, slug, "principal", Permission.FEE_MANAGE.value)
    await _assign(pg_async_session, slug, "u_principal", "principal")
    await pg_async_session.commit()

    access = await _resolve(
        pg_async_session, "u_principal", "principal", slug, {Module.ATTENDANCE_CORE}
    )
    assert Permission.FEE_MANAGE.value not in access.permissions


@pytest.mark.asyncio
async def test_several_roles_add_up(pg_async_session):
    """A person may hold more than one role."""
    from app.models.institution_role import InstitutionRole

    slug = await _make_institution(pg_async_session, "rls-campus-c")
    await _make_user(pg_async_session, slug, "u_both", "admin")
    for key, name, permission in (
        ("dean", "Dean", Permission.FEE_MANAGE.value),
        ("exam_cell", "Exam Cell", Permission.EXAM_SCHEDULE.value),
    ):
        pg_async_session.add(
            InstitutionRole(
                institution_id=slug,
                role_key=key,
                name=name,
                scope_class=str(ScopeClass.INSTITUTION),
                is_system=False,
            )
        )
        await _grant(pg_async_session, slug, key, permission)
        await _assign(pg_async_session, slug, "u_both", key)
    await pg_async_session.commit()

    access = await _resolve(
        pg_async_session,
        "u_both",
        "admin",
        slug,
        {Module.ATTENDANCE_CORE, Module.FEES, Module.EXAMINATIONS},
    )
    assert Permission.FEE_MANAGE.value in access.permissions
    assert Permission.EXAM_SCHEDULE.value in access.permissions
    assert set(access.role_keys) == {"dean", "exam_cell"}


@pytest.mark.asyncio
async def test_a_withhold_always_applies(pg_async_session):
    """An explicit withhold survives everything else."""
    from app.models.institution_role import InstitutionRole, UserCapabilityOverride

    slug = await _make_institution(pg_async_session, "rls-campus-d")
    await _make_user(pg_async_session, slug, "u_no", "admin")
    pg_async_session.add(
        InstitutionRole(
            institution_id=slug,
            role_key="admin",
            name="Administrator",
            scope_class=str(ScopeClass.INSTITUTION),
            is_system=True,
        )
    )
    await _grant(pg_async_session, slug, "admin", Permission.FEE_MANAGE.value)
    await _assign(pg_async_session, slug, "u_no", "admin")
    # The withhold is the user-level override below. Adding a second
    # InstitutionRolePermission for the same (institution, role, permission)
    # would violate the composite primary key - a role permission is one row.
    pg_async_session.add(
        UserCapabilityOverride(
            user_id="u_no",
            institution_id=slug,
            permission=Permission.FEE_MANAGE.value,
            allowed=False,
        )
    )
    await pg_async_session.commit()

    access = await _resolve(
        pg_async_session, "u_no", "admin", slug, {Module.ATTENDANCE_CORE, Module.FEES}
    )
    assert Permission.FEE_MANAGE.value not in access.permissions


@pytest.mark.asyncio
async def test_a_person_grant_cannot_exceed_the_ceiling(pg_async_session):
    """An individual's grant is bounded by the module ceiling too."""
    from app.models.institution_role import UserCapabilityOverride

    slug = await _make_institution(pg_async_session, "rls-campus-e")
    await _make_user(pg_async_session, slug, "u_special", "faculty")
    pg_async_session.add(
        UserCapabilityOverride(
            user_id="u_special",
            institution_id=slug,
            permission=Permission.FEE_MANAGE.value,
            allowed=True,
        )
    )
    await pg_async_session.commit()

    access = await _resolve(
        pg_async_session, "u_special", "faculty", slug, {Module.ATTENDANCE_CORE}
    )
    assert Permission.FEE_MANAGE.value not in access.permissions


@pytest.mark.asyncio
async def test_an_institution_with_no_roles_behaves_as_before(pg_async_session):
    """Nothing changes until the institution says otherwise."""
    slug = await _make_institution(pg_async_session, "rls-campus-f")
    await _make_user(pg_async_session, slug, "u_plain", "admin")
    await pg_async_session.commit()

    access = await _resolve(
        pg_async_session,
        "u_plain",
        "admin",
        slug,
        {Module.ATTENDANCE_CORE, Module.FEES, Module.EXAMINATIONS, Module.ADMISSIONS},
    )
    assert access.from_static_map is True
    assert Permission.FEE_MANAGE.value in access.permissions
    assert Permission.ADMISSION_APPROVE.value in access.permissions


@pytest.mark.asyncio
async def test_an_expired_assignment_grants_nothing(pg_async_session):
    """A role that ran out is not a role."""
    from app.models.institution_role import InstitutionRole, UserRole

    slug = await _make_institution(pg_async_session, "rls-campus-g")
    await _make_user(pg_async_session, slug, "u_gone", "faculty")
    pg_async_session.add(
        InstitutionRole(
            institution_id=slug,
            role_key="temp",
            name="Temporary",
            scope_class=str(ScopeClass.INSTITUTION),
        )
    )
    await _grant(pg_async_session, slug, "temp", Permission.FEE_MANAGE.value)
    pg_async_session.add(
        UserRole(
            id="ur_gone_temp",
            user_id="u_gone",
            institution_id=slug,
            role_key="temp",
            expires_at=datetime.now(UTC) - timedelta(days=1),
        )
    )
    await pg_async_session.commit()

    access = await _resolve(
        pg_async_session, "u_gone", "faculty", slug, {Module.ATTENDANCE_CORE, Module.FEES}
    )
    assert Permission.FEE_MANAGE.value not in access.permissions
