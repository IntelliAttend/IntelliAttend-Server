"""Monday desk P0 regressions: blank roll numbers, operator provisioning."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.base import Base
from app.models.institution import Institution
from app.services.admission_service import AdmissionService


def test_f1_three_consecutive_blank_roll_numbers_are_distinct():
    rolls = [
        AdmissionService.resolve_enrolment_roll("", f"ADM00000{i}")
        for i in (1, 2, 3)
    ]
    assert rolls == ["ADM000001", "ADM000002", "ADM000003"]
    assert len(set(rolls)) == 3
    assert AdmissionService.resolve_enrolment_roll("  roll-7 ", "ADM000004") == "ROLL-7"


@pytest.mark.asyncio
async def test_f3_operator_provisioning_allowed_on_active_unit(monkeypatch):
    import importlib

    platform_router = importlib.import_module("app.modules.platform.router")
    from app.modules.platform import setup_service

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with factory() as session:
        session.add(Institution(id="active-desk", slug="active-desk", name="Active Desk", timezone="Asia/Kolkata", status="active"))
        session.add(Institution(id="prelive-desk", slug="prelive-desk", name="Pre-live Desk", timezone="Asia/Kolkata", status="provisioning"))
        await session.commit()

    monkeypatch.setattr(platform_router, "get_session_factory", lambda: factory)
    async def _fake_provision(session, **kw):
        return dict(kw)

    monkeypatch.setattr(setup_service, "provision_operator", _fake_provision)

    ctx = SimpleNamespace(user_id="ops", email="ops@x.com", role="super_admin")
    body = SimpleNamespace(institution_id="active-desk", name="Desk Accountant",
                           email="accountant@desk.local", responsibilities=[{"role": "admin"}])
    out = await platform_router.provision_operator(body, ctx)
    assert out["email"] == "accountant@desk.local"

    body_prelive = SimpleNamespace(**{**vars(body), "institution_id": "prelive-desk"})
    with pytest.raises(HTTPException) as exc:
        await platform_router.provision_operator(body_prelive, ctx)
    assert exc.value.status_code == 403
    assert exc.value.detail["error_code"] == "HANDOVER_GATE_BLOCKED"
    await engine.dispose()
