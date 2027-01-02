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


def test_campus_scope_imports_true() -> None:
    import inspect as _i

    from app.core.tenancy import campus_scope
    src = _i.getsource(campus_scope.campus_criteria_expr)
    assert "return true()" in src.lower() or "true()" in src
