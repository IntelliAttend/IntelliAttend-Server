"""Regression tests for ad-hoc fixes: campus scoping + password reset 422."""

from __future__ import annotations

import inspect

from app.modules.access import router as access_router


def test_reset_password_body_is_optional() -> None:
    fn = access_router.reset_access_user_password
    sig = inspect.signature(fn)
    body_param = sig.parameters.get("body")
    assert body_param is not None, "body parameter missing"
    assert body_param.default is not inspect.Parameter.empty, "body must have a default (optional)"


def test_campus_scope_empty_bind_fails_closed() -> None:
    """A campus-scoped user with zero campuses must NOT see all campus rows."""
    from sqlalchemy.dialects import postgresql

    from app.core.tenancy import campus_scope
    from app.models.admission import Admission

    expr = campus_scope.campus_criteria_expr(Admission, "direct", None)
    compiled = str(expr.compile(dialect=postgresql.dialect()))
    assert compiled.strip().lower() in {"false", "0 = 1"} or "false" in compiled.lower()
