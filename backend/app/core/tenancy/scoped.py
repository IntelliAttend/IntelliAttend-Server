"""Scoped, composable authority engine.

The single answer to "may this person do THIS, HERE". No job titles appear
anywhere in this module. Authority comes only from role bundles bound to
organizational nodes.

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

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy.capabilities import Capability, capabilities_for_modules


async def _load_unit(session: AsyncSession, institution_id: str, unit_id: str) -> Any | None:
    from app.models.org_structure import OrgUnit

    return (
        await session.execute(
            select(OrgUnit).where(
                OrgUnit.institution_id == institution_id, OrgUnit.id == unit_id
            )
        )
    ).scalar_one_or_none()


async def unit_chain(
    session: AsyncSession, institution_id: str, unit_id: str
) -> list[str]:
    """Target node first, then every ancestor up to the root.

    Cross-tenant and unknown nodes return an empty chain — deny by default.
    """
    from app.models.org_structure import OrgUnit

    chain: list[str] = []
    seen: set[str] = set()
    current = unit_id
    while current and current not in seen:
        seen.add(current)
        row = (
            await session.execute(
                select(OrgUnit).where(
                    OrgUnit.institution_id == institution_id, OrgUnit.id == current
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
    from app.models.org_structure import OrgUnit

    if await _load_unit(session, institution_id, unit_id) is None:
        return []
    out: list[str] = []
    frontier = [unit_id]
    while frontier:
        parent = frontier.pop()
        out.append(parent)
        children = (
            await session.execute(
                select(OrgUnit.id).where(
                    OrgUnit.institution_id == institution_id, OrgUnit.parent_id == parent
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
    from app.models.org_structure import OrgAssignment, RoleBundle

    chain = await unit_chain(session, institution_id, unit_id)
    if not chain:
        return frozenset()

    modules = modules if modules is not None else await _effective_modules(session, institution_id)
    ceiling = capabilities_for_modules(modules)

    assignments = (
        await session.execute(
            select(OrgAssignment, RoleBundle).join(
                RoleBundle, RoleBundle.id == OrgAssignment.bundle_id
            ).where(
                OrgAssignment.institution_id == institution_id,
                OrgAssignment.user_id == user_id,
                OrgAssignment.org_unit_id.in_(chain),
            )
        )
    ).all()

    granted: set[Capability] = set()
    for assignment, bundle in assignments:
        if assignment.org_unit_id != unit_id and not assignment.inherit:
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
    from sqlalchemy import func

    from app.models.org_structure import OrgAssignment, OrgUnit

    chain = await unit_chain(session, institution_id, unit_id)
    if not chain:
        return False, set()

    root_id = chain[-1]
    root_binding = (
        await session.execute(
            select(func.count())
            .select_from(OrgAssignment)
            .where(
                OrgAssignment.institution_id == institution_id,
                OrgAssignment.user_id == user_id,
                OrgAssignment.org_unit_id == root_id,
            )
        )
    ).scalar_one()
    if root_binding:
        return True, set()

    units = await subtree(session, institution_id, unit_id)
    if not units:
        return False, set()
    rows = (
        await session.execute(
            select(OrgUnit.resource_id).where(
                OrgUnit.institution_id == institution_id,
                OrgUnit.id.in_(units),
                OrgUnit.resource_id.is_not(None),
            )
        )
    ).scalars().all()
    return False, {str(r) for r in rows}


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

    from app.models.department import Section

    ids = set(resource_ids)
    rows = (
        await session.execute(
            select(Section.id).where(
                Section.institution_id == institution_id,
                Section.department_id.in_(resource_ids),
            )
        )
    ).scalars().all()
    ids.update(str(r) for r in rows)
    return ids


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
