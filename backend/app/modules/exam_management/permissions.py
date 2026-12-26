"""Permission helpers for the examination paper management module.

The Exam Branch is an institution-defined role, so nothing here keys on a
role name. A caller either holds the permission or does not; the router
enforces that with the shared ``authorize`` dependency, and the service
enforces ownership on top of it.
"""

from __future__ import annotations

from fastapi import Depends, HTTPException

from app.core.authorization import AuthContext, authorize
from app.core.rbac.permissions import Permission

#: Anyone allowed to read a paper's authored content: the branch (manage,
#: assign, review) and the faculty who must edit their own assigned paper.
PAPER_READ_PERMISSIONS: tuple[Permission, ...] = (
    Permission.EXAM_PAPER_MANAGE,
    Permission.EXAM_PAPER_ASSIGN,
    Permission.EXAM_PAPER_REVIEW,
    Permission.EXAM_PAPER_CONTRIBUTE,
)

#: Anyone allowed to read a template design (needed to render a paper).
TEMPLATE_READ_PERMISSIONS: tuple[Permission, ...] = (
    Permission.EXAM_TEMPLATE_MANAGE,
    Permission.EXAM_PAPER_MANAGE,
    Permission.EXAM_PAPER_ASSIGN,
    Permission.EXAM_PAPER_REVIEW,
    Permission.EXAM_PAPER_CONTRIBUTE,
)

#: The branch roles that own papers: everything except contribution.
BRANCH_PERMISSIONS: tuple[Permission, ...] = (
    Permission.EXAM_PAPER_MANAGE,
    Permission.EXAM_PAPER_ASSIGN,
    Permission.EXAM_PAPER_REVIEW,
)


def has_any(ctx: AuthContext, permissions: tuple[Permission, ...]) -> bool:
    return any(p.value in ctx.permissions for p in permissions)


def is_branch(ctx: AuthContext) -> bool:
    """True when the caller holds a paper-management (branch) permission."""
    return has_any(ctx, BRANCH_PERMISSIONS)


def require_any(*permissions: Permission):
    """Dependency: pass when the caller holds at least one of the permissions.

    ``authorize(permissions=[...])`` requires ALL listed permissions, which
    is the wrong shape for a read that several roles share. This wraps the
    same context and applies the any-of rule.
    """

    async def dependency(ctx: AuthContext = Depends(authorize())) -> AuthContext:
        if not has_any(ctx, permissions):
            raise HTTPException(
                status_code=403,
                detail={
                    "error_code": "INSUFFICIENT_PERMISSIONS",
                    "missing": [p.value for p in permissions],
                },
            )
        return ctx

    return dependency
