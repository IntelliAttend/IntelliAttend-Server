"""Phase 4 governance & provisioning regression tests (G-02..G-18)."""

from datetime import UTC, datetime

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.core.rbac.permissions import Permission
from app.core.rbac.policies import has_permission
from app.core.tenant_lifecycle import ONBOARDING_STEPS
from app.models.accounts import FinancialYear
from app.models.institution import Institution
from app.models.institution_module import InstitutionModule
from app.models.organization import Organization
from app.modules.me.router import NAVIGATION
from app.modules.platform import organization_service, service
from tests.tenancy.test_platform import _session


@pytest.mark.asyncio
async def test_g14_org_attached_and_standalone_creation_set_organization_id():
    engine, factory = await _session()
    async with factory() as session:
        session.add(Organization(id="org_p4", name="Phase4 Group", slug="phase4-group", status="active"))
        await session.flush()
        await organization_service.create_institution_under_organization(
            session, organization_id="org_p4", name="Attached Wing", slug="p4-attached",
            timezone="Asia/Kolkata", plan=None, modules=None,
            unit_type="central", institution_type="central",
            actor_id="ops", actor_email="ops@x.com",
        )
        await service.create_institution(
            session, name="Standalone School", slug="p4-standalone",
            timezone="Asia/Kolkata", actor_id="ops", actor_email="ops@x.com",
        )
        attached = await session.get(Institution, "p4-attached")
        standalone = await session.get(Institution, "p4-standalone")
        assert attached.organization_id == "org_p4" and attached.unit_type == "central"
        assert standalone.organization_id and standalone.organization_id.startswith("org_")
        org = await session.get(Organization, standalone.organization_id)
        assert org is not None
    await engine.dispose()


@pytest.mark.asyncio
async def test_g17_and_g06_identity_update_and_active_type_lock(monkeypatch):
    from types import SimpleNamespace

    from app.core import settings as settings_mod
    from app.modules.institution_settings import router as identity_router
    from app.modules.institution_settings.router import update_institution_identity

    engine, factory = await _session()
    monkeypatch.setattr(identity_router, "get_session_factory", lambda: factory)
    monkeypatch.setattr(settings_mod, "get_session_factory", lambda: factory)
    async with factory() as session:
        await service.create_institution(
            session, name="Identity School", slug="p4-identity",
            timezone="Asia/Kolkata", actor_id="ops", actor_email="ops@x.com",
        )
        ctx = SimpleNamespace(institution_id="p4-identity", user_id="ops", role="admin")
        from app.core.tenancy.context import tenant_scope

        with tenant_scope("p4-identity", role="admin", status="active"):
            result = await update_institution_identity(
                SimpleNamespace(institution_type="k12", archetype="k12_school",
                                institution_bands=None, institution_subtype=None, progression_rule=None),
                ctx,
            )
        assert result["institution_type"] == "k12"
        inst = await session.get(Institution, "p4-identity")
        inst.status = "active"
        await session.commit()
        with tenant_scope("p4-identity", role="admin", status="active"):
            with pytest.raises(HTTPException) as exc:
                await update_institution_identity(
                    SimpleNamespace(institution_type="college", archetype="engineering_college",
                                    institution_bands=None, institution_subtype=None, progression_rule=None),
                    ctx,
                )
        assert exc.value.status_code == 409
        assert exc.value.detail["error_code"] == "INSTITUTION_TYPE_LOCKED"
    await engine.dispose()


@pytest.mark.asyncio
async def test_g18_fresh_unit_has_active_financial_year_and_series():
    from app.services.system.document_series_service import DocumentSeriesService

    engine, factory = await _session()
    async with factory() as session:
        await service.create_institution(
            session, name="Finance School", slug="p4-finance",
            timezone="Asia/Kolkata", actor_id="ops", actor_email="ops@x.com",
        )
        fy = (await session.execute(
            select(FinancialYear).where(FinancialYear.institution_id == "p4-finance")
        )).scalars().all()
        assert len(fy) == 1 and fy[0].is_active is True
        today = datetime.now(UTC).date()
        assert fy[0].starts_on <= today <= fy[0].ends_on

        from app.core.tenancy.context import tenant_scope

        with tenant_scope("p4-finance", role="admin", status="active"):
            series = await DocumentSeriesService.allocate(
                series_key="receipt", fiscal_key=fy[0].code, prefix="RCPT", session=session,
            )
        assert series["number"].startswith("RCPT") and series["value"] == 1
    await engine.dispose()


def test_g02_academic_readiness_steps_non_blocking():
    by_key = {s.key: s for s in ONBOARDING_STEPS}
    for key in ("structure", "time", "timetable", "smoke", "archetype", "people"):
        assert by_key[key].mandatory is False
    for key in ("identity", "modules", "statutory_pending"):
        assert by_key[key].mandatory is True


def test_g03_super_admin_infra_nav_has_no_academic_dead_links():
    infra = [n for n in NAVIGATION if "infra" in (n.get("axes") or [])]
    assert not any(
        x in n["route"] for n in infra
        for x in ("/timetable", "/calendar", "/exam-", "/authority-documents", "/scheduled-actions", "/slot-definitions", "/planning-grids")
    )


def test_g05_g07_institution_admin_setup_permissions():
    for perm in (
        Permission.CONFIG_VIEW, Permission.CONFIG_UPDATE, Permission.ACADEMIC_MANAGE,
        Permission.TIMETABLE_PUBLISH, Permission.USER_VIEW, Permission.COURSE_CREATE,
    ):
        assert has_permission("institution_admin", perm)
        assert has_permission("admin", Permission.CONFIG_UPDATE)
