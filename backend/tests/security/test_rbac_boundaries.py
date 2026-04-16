import pytest
from fastapi import HTTPException

from app.core.constants import UserRole
from app.core.rbac.dependencies import require_infra_mode, require_permission
from app.core.rbac.permissions import Permission, UserMode
from app.schemas.auth_schema import UserProfile

# Mock Users
super_admin = UserProfile(
    id="1", user_id="SA01", name="Zeus", email="sa@ia.com", role=UserRole.SUPER_ADMIN
)
college_admin = UserProfile(
    id="2", user_id="CA01", name="Hera", email="ca@ia.com", role=UserRole.ADMIN
)
faculty = UserProfile(
    id="3", user_id="F01", name="Apollo", email="fac@ia.com", role=UserRole.FACULTY
)


def test_tenant_creation_permission():
    """Verify ONLY Super Admin can create tenants"""

    # Super Admin -> ALLOWED
    checker = require_permission(Permission.TENANT_CREATE)
    assert checker(super_admin) == super_admin

    # College Admin -> DENIED
    with pytest.raises(HTTPException) as exc:
        checker(college_admin)
    assert exc.value.status_code == 403


def test_infra_mode_enforcement():
    """Verify Infrastructure Mode requirement"""

    # 1. Super Admin WITHOUT Header -> DENIED (Conflict)
    with pytest.raises(HTTPException) as exc:
        require_infra_mode(x_mode=UserMode.PLATFORM, user=super_admin)
    assert exc.value.status_code == 409

    # 2. Super Admin WITH Header -> ALLOWED
    assert require_infra_mode(x_mode=UserMode.INFRASTRUCTURE, user=super_admin) == super_admin

    # 3. College Admin WITH Header -> DENIED (Forbidden)
    # Even if they try to hack the header, they lack base permission
    with pytest.raises(HTTPException) as exc:
        require_infra_mode(x_mode=UserMode.INFRASTRUCTURE, user=college_admin)
    assert exc.value.status_code == 403


def test_faculty_limitations():
    """Verify Faculty cannot touch Configs"""
    checker = require_permission(Permission.CONFIG_UPDATE)

    with pytest.raises(HTTPException) as exc:
        checker(faculty)
    assert exc.value.status_code == 403
