"""Scoped, composable authority engine.

The single answer to "may this person do THIS, HERE". No job titles appear
anywhere in this module. Authority comes only from role bundles bound to
scope nodes, each of which links to a real campus, department, program or
section (never an untyped copy of the hierarchy).

Rules implemented here:

* top-down inheritance — a binding at a node covers that node and all its
  descendants;
* no upward inheritance — a binding at a branch never grants authority over
  its parent or siblings;
* deny by default — missing binding, missing capability or unknown node all
  deny;
* subscription ceiling — capabilities whose module the tenant has not bought
  are never returned;
* delegation ceiling — a grantor may only hand out capabilities they already
  hold at the target node.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy.capabilities import Capability, capabilities_for_modules


async def _load_unit(session: AsyncSession, institution_id: str, unit_id: str) -> Any | None:
    from app.models.org_structure import ScopeNode

    return (
        await session.execute(
            select(ScopeNode).where(
                ScopeNode.institution_id == institution_id, ScopeNode.id == unit_id
            )
        )
    ).scalar_one_or_none()


async def unit_chain(
    session: AsyncSession, institution_id: str, unit_id: str
) -> list[str]:
    """Target node first, then every ancestor up to the root.

    Cross-tenant and unknown nodes return an empty chain — deny by default.
    """
    from app.models.org_structure import ScopeNode

    chain: list[str] = []
    seen: set[str] = set()
    current = unit_id
    while current and current not in seen:
        seen.add(current)
        row = (
            await session.execute(
                select(ScopeNode).where(
                    ScopeNode.institution_id == institution_id, ScopeNode.id == current
                )
            )
        ).scalar_one_or_none()
        if row is None:
            return []
        chain.append(current)
        current = row.parent_id
    return chain


async def subtree(session: AsyncSession, institution_id: str, unit_id: str) -> list[str]:
    """The node and all its descendants — the data scope of a branch binding."""
    from app.models.org_structure import ScopeNode

    if await _load_unit(session, institution_id, unit_id) is None:
        return []
    out: list[str] = []
    frontier = [unit_id]
    while frontier:
        parent = frontier.pop()
        out.append(parent)
        children = (
            await session.execute(
                select(ScopeNode.id).where(
                    ScopeNode.institution_id == institution_id, ScopeNode.parent_id == parent
                )
            )
        ).scalars().all()
        frontier.extend(children)
    return out


async def _effective_modules(session: AsyncSession, institution_id: str) -> frozenset[str]:
    from datetime import UTC, datetime

    from app.core.tenancy.entitlements import effective_modules
    from app.models.institution_module import InstitutionModule

    rows = (
        await session.execute(
            select(
                InstitutionModule.module_code,
                InstitutionModule.enabled,
                InstitutionModule.expires_at,
            ).where(InstitutionModule.institution_id == institution_id)
        )
    ).all()
    return frozenset(
        str(m)
        for m in effective_modules([(c, bool(e), x) for c, e, x in rows], now=datetime.now(UTC))
    )


async def effective_capabilities(
    session: AsyncSession,
    *,
    institution_id: str,
    user_id: str,
    unit_id: str,
    modules: frozenset[str] | None = None,
    role: str | None = None,
) -> frozenset[Capability]:
    """Capabilities this person holds at this exact node.

    Bindings on ancestors apply only when they inherit; a binding on the target
    node always applies. Sibling and parent nodes are never consulted beyond
    the ancestor chain.
    """
    from app.models.org_structure import RoleBundle, ScopeAssignment

    chain = await unit_chain(session, institution_id, unit_id)
    if not chain:
        return frozenset()

    modules = modules if modules is not None else await _effective_modules(session, institution_id)
    ceiling = capabilities_for_modules(modules)

    assignments = (
        await session.execute(
            select(ScopeAssignment, RoleBundle).join(
                RoleBundle, RoleBundle.id == ScopeAssignment.bundle_id
            ).where(
                ScopeAssignment.institution_id == institution_id,
                ScopeAssignment.user_id == user_id,
                ScopeAssignment.scope_node_id.in_(chain),
            )
        )
    ).all()

    granted: set[Capability] = set()
    for assignment, bundle in assignments:
        if assignment.scope_node_id != unit_id and not assignment.inherit:
            continue
        try:
            codes = json.loads(bundle.capabilities_json)
        except Exception:
            codes = []
        for code in codes:
            try:
                cap = Capability(code)
            except ValueError:
                continue
            if cap in ceiling:
                granted.add(cap)

    # Explicit capability OFF switches withhold the action everywhere — the
    # same override the persona matrix exposes in the Super Admin console.
    from app.core.tenancy.capabilities import persona_for_role
    from app.models.role_capability import RoleCapability
    from app.models.user import User

    if role is None:
        user_row = await session.get(User, user_id)
        role = getattr(user_row, "role", None) if user_row else None
    if role:
        persona = persona_for_role(role)
        denies = (
            await session.execute(
                select(RoleCapability.capability).where(
                    RoleCapability.institution_id == institution_id,
                    RoleCapability.persona == persona,
                    RoleCapability.allowed.is_(False),
                )
            )
        ).scalars().all()
        for code in denies:
            try:
                granted.discard(Capability(code))
            except ValueError:
                continue
    return frozenset(granted)


async def scoped_can(
    session: AsyncSession,
    *,
    institution_id: str,
    user_id: str,
    unit_id: str,
    capability: Capability | str,
    role: str | None = None,
) -> bool:
    """The deny-by-default check used by the central gate."""
    cap = capability if isinstance(capability, Capability) else Capability(capability)
    return cap in await effective_capabilities(
        session, institution_id=institution_id, user_id=user_id, unit_id=unit_id, role=role
    )


async def can_grant(
    session: AsyncSession,
    *,
    institution_id: str,
    grantor_id: str,
    target_unit_id: str,
    capability: Capability | str,
) -> bool:
    """Delegation ceiling: nobody can grant what they do not hold at the node."""
    return await scoped_can(
        session,
        institution_id=institution_id,
        user_id=grantor_id,
        unit_id=target_unit_id,
        capability=capability,
    )


async def scoped_resources(
    session: AsyncSession, institution_id: str, user_id: str, unit_id: str,
    role: str | None = None,
) -> tuple[bool, set[str]]:
    """Data scope of an active organizational node.

    Returns (unrestricted, resource_ids). A root binding means the whole
    institution is visible. Otherwise only business resources linked to the
    node's subtree are visible. An empty resource set means no links have been
    configured yet, which fails open — never silently hide a tenant's data.
    """
    from sqlalchemy import func, or_

    from app.models.org_structure import ScopeAssignment, ScopeNode

    chain = await unit_chain(session, institution_id, unit_id)
    if not chain:
        return False, set()

    root_id = chain[-1]
    root_binding = (
        await session.execute(
            select(func.count())
            .select_from(ScopeAssignment)
            .where(
                ScopeAssignment.institution_id == institution_id,
                ScopeAssignment.user_id == user_id,
                ScopeAssignment.scope_node_id == root_id,
            )
        )
    ).scalar_one()
    if root_binding:
        return True, set()

    units = await subtree(session, institution_id, unit_id)
    if not units:
        return False, set()

    # Typed links: gather every real resource the subtree covers. Downstream
    # expanders (scoped_section_ids / scoped_user_ids) still accept one set,
    # so their contract is unchanged - only the source of the ids is honest.
    nodes = (
        await session.execute(
            select(ScopeNode).where(
                ScopeNode.institution_id == institution_id,
                ScopeNode.id.in_(units),
                or_(
                    ScopeNode.campus_id.is_not(None),
                    ScopeNode.department_id.is_not(None),
                    ScopeNode.program_id.is_not(None),
                    ScopeNode.section_id.is_not(None),
                ),
            )
        )
    ).scalars().all()
    ids: set[str] = set()
    for node in nodes:
        for value in (node.campus_id, node.department_id, node.program_id, node.section_id):
            if value is not None:
                ids.add(str(value))
    return False, ids


async def request_scope(
    session: AsyncSession, request: Any, ctx: Any
) -> set[str] | None:
    """Resource IDs allowed for this request's active org node.

    Returns None when no scope was requested or the caller holds a root
    binding (no row filter). Otherwise a set of resource IDs to filter by.
    """
    unit = request.headers.get("x-org-unit")
    if not unit:
        return None
    from app.core.tenancy.context import get_required_tenant

    tctx = get_required_tenant()
    if tctx is None or not tctx.tenant_id:
        return None
    unrestricted, ids = await scoped_resources(
        session, tctx.tenant_id, ctx.user_id, unit, role=ctx.role
    )
    return None if unrestricted else ids


async def scoped_section_ids(
    session: AsyncSession, institution_id: str, resource_ids: set[str] | None
) -> set[str] | None:
    """Expand linked departments into their section IDs for section-owned rows."""
    if resource_ids is None:
        return None
    from sqlalchemy import select

    from app.models.department import Program, Section

    ids = set(resource_ids)
    # Sections hang off a program; the program carries the department link.
    rows = (
        await session.execute(
            select(Section.id)
            .join(Program, Section.program_id == Program.id)
            .where(
                Section.institution_id == institution_id,
                Program.department_id.in_(resource_ids),
            )
        )
    ).scalars().all()
    ids.update(str(r) for r in rows)
    return ids


async def scoped_user_ids(
    session: AsyncSession, institution_id: str, resource_ids: set[str] | None
) -> set[str] | None:
    """Expand linked departments into the user IDs employed there.

    Used by person-owned rows (leave requests, notifications, approvals) whose
    only scope link is the actor's faculty department.
    """
    if resource_ids is None:
        return None
    from app.models.faculty_profile import FacultyProfile

    rows = (
        await session.execute(
            select(FacultyProfile.user_id).where(
                FacultyProfile.institution_id == institution_id,
                FacultyProfile.department_id.in_(resource_ids),
            )
        )
    ).scalars().all()
    return {str(r) for r in rows}


async def scoped_user_phones(
    session: AsyncSession, institution_id: str, user_ids: set[str] | None
) -> set[str] | None:
    """Phone numbers of the scoped users — for phone-addressed messaging rows."""
    if user_ids is None:
        return None
    if not user_ids:
        return set()
    from app.models.user import User

    rows = (
        await session.execute(
            select(User.phone).where(
                User.institution_id == institution_id,
                User.id.in_(user_ids),
                User.phone.is_not(None),
            )
        )
    ).scalars().all()
    return {str(r) for r in rows if r}


async def scoped_student_ids(
    session: AsyncSession, institution_id: str, resource_ids: set[str] | None
) -> set[str] | None:
    """Students enrolled in sections inside the active scope's departments."""
    if resource_ids is None:
        return None
    section_ids = await scoped_section_ids(session, institution_id, resource_ids)
    if not section_ids:
        return set()
    from app.models.enrollment import Enrollment

    rows = (
        await session.execute(
            select(Enrollment.student_id).where(
                Enrollment.institution_id == institution_id,
                Enrollment.section_id.in_(section_ids),
            )
        )
    ).scalars().all()
    return {str(r) for r in rows}


def gated_scoped_student():
    """Deny when the target student is outside the active org-node scope.

    Mount on resource-by-id endpoints (discipline, etc.). With no X-Org-Unit
    header the gate is a no-op, preserving existing behaviour.
    """
    from app.core.authorization import AuthContext, authorize
    from app.core.database import get_session_factory
    from app.core.tenancy.context import get_required_tenant

    async def _guard(
        request: Request,
        student_id: str,
        ctx: AuthContext = Depends(authorize()),
    ) -> AuthContext:
        tctx = get_required_tenant()
        if tctx is None or not tctx.tenant_id or not request.headers.get("x-org-unit"):
            return ctx
        factory = get_session_factory()
        async with factory() as session:
            resource_ids = await request_scope(session, request, ctx)
            if resource_ids is None:
                return ctx
            allowed = await scoped_student_ids(session, tctx.tenant_id, resource_ids)
        if allowed is not None and student_id not in allowed:
            raise HTTPException(
                status_code=403,
                detail={"error_code": "SCOPED_RESOURCE_DENIED", "student_id": student_id},
            )
        return ctx

    return _guard


async def assert_department_in_scope(
    session: AsyncSession, request: Any, ctx: Any, department_id: str | None
) -> None:
    """Deny creating a person in a department outside the active org node."""
    resource_ids = await request_scope(session, request, ctx)
    if resource_ids is None or not department_id:
        return
    if department_id not in resource_ids:
        raise HTTPException(
            status_code=403,
            detail={"error_code": "SCOPED_RESOURCE_DENIED", "department_id": department_id},
        )


async def assert_section_in_scope(
    session: AsyncSession, request: Any, ctx: Any, section_id: str | None
) -> None:
    """Deny creating a student in a section outside the active org node."""
    resource_ids = await request_scope(session, request, ctx)
    if resource_ids is None or not section_id:
        return
    from app.models.department import Program, Section

    row = (
        await session.execute(
            select(Program.department_id)
            .join(Section, Section.program_id == Program.id)
            .where(Section.id == section_id)
        )
    ).scalar_one_or_none()
    if row is not None and str(row) not in resource_ids:
        raise HTTPException(
            status_code=403,
            detail={"error_code": "SCOPED_RESOURCE_DENIED", "section_id": section_id},
        )


def scope_column(query: Any, column: Any, resource_ids: set[str], unrestricted: bool = False) -> Any:
    """Filter a query to visible resources. No configured links = no filter."""
    if unrestricted or not resource_ids:
        return query
    return query.where(column.in_(resource_ids))


__all__ = [
    "unit_chain",
    "subtree",
    "effective_capabilities",
    "scoped_can",
    "scoped_resources",
    "scoped_section_ids",
    "request_scope",
    "scope_column",
    "can_grant",
]
