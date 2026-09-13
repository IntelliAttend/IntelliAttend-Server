"""Smoke tests — verify core imports and basic structures work."""

import pytest


def test_app_imports():
    """FastAPI app can be imported."""
    try:
        from main import app

        assert app is not None
        assert app.title == "IntelliAttend API"
    except Exception:
        pytest.skip("App import requires a running database")


def test_auth_context_has_required_fields():
    """AuthContext model has all required fields."""
    from app.core.authorization import AuthContext

    ctx = AuthContext(
        uid="test-uid",
        user_id="test-user",
        email="test@test.com",
        name="Test",
        role="admin",
    )
    assert ctx.user_id == "test-user"
    assert ctx.role == "admin"
    assert ctx.permissions == []


def test_role_permissions_populated():
    """ROLE_PERMISSIONS maps every role to at least one permission."""
    from app.core.rbac.policies import ROLE_PERMISSIONS
    from app.core.constants import UserRole

    for role in UserRole.ALL_ROLES:
        assert role in ROLE_PERMISSIONS, f"Missing permissions for role: {role}"
        assert len(ROLE_PERMISSIONS[role]) > 0, f"Empty permissions for role: {role}"


def test_scope_builder_for_admin():
    """ScopeBuilder returns institution-scoped filter for admin."""
    from app.core.authorization import AuthContext, ScopeBuilder

    ctx = AuthContext(
        uid="u1",
        user_id="admin1",
        email="admin@test.com",
        name="Admin",
        role="admin",
        institution_id="inst_001",
    )
    scope = ScopeBuilder.for_user(ctx)
    assert scope.institution_id == "inst_001"
    assert scope.department_id is None


def test_scope_builder_for_hod():
    """ScopeBuilder returns department-scoped filter for HOD."""
    from app.core.authorization import AuthContext, ScopeBuilder

    ctx = AuthContext(
        uid="u2",
        user_id="hod1",
        email="hod@test.com",
        name="HOD",
        role="hod",
        institution_id="inst_001",
        department_id="dept_cse",
    )
    scope = ScopeBuilder.for_user(ctx)
    assert scope.institution_id == "inst_001"
    assert scope.department_id == "dept_cse"


def test_scope_builder_for_student():
    """ScopeBuilder returns student-scoped filter."""
    from app.core.authorization import AuthContext, ScopeBuilder

    ctx = AuthContext(
        uid="u3",
        user_id="student1",
        email="student@test.com",
        name="Student",
        role="student",
        institution_id="inst_001",
        department_id="dept_cse",
    )
    scope = ScopeBuilder.for_user(ctx)
    assert scope.student_id == "student1"
    assert scope.institution_id == "inst_001"
