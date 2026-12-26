"""API-021: public API keys enforce scopes and carry a tenant."""

import pytest
from fastapi import HTTPException

from app.modules.integrations.router import _bind_key_tenant, _require_scope


def test_scope_required():
    with pytest.raises(HTTPException) as exc:
        _require_scope({"scopes": []}, "report:read")
    assert exc.value.status_code == 403


def test_matching_scope_allowed():
    assert _require_scope({"scopes": ["report:read"]}, "report:read") is None
    assert _require_scope({"scopes": ["admin"]}, "students:read") is None


def test_key_without_tenant_refused():
    with pytest.raises(HTTPException) as exc:
        _bind_key_tenant({"id": "k1", "institution_id": None})
    assert exc.value.status_code == 403


def test_key_tenant_bound():
    from app.core.tenancy.context import get_tenant_context

    _bind_key_tenant({"id": "k1", "institution_id": "tenant-a"})
    ctx = get_tenant_context()
    assert ctx is not None and ctx.tenant_id == "tenant-a"
