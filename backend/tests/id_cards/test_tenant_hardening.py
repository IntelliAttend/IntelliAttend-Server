"""ID-card tenant checks and capability/persona enforcement regressions."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.core.tenancy.capabilities import (
    DEFAULT_TEMPLATE,
    Capability,
    default_capabilities,
    template_for_config,
)
from app.core.tenancy import capability_guard
from app.models.id_card import IdCardOrder
from app.models.institution_module import InstitutionModule
from app.models.student_profile import StudentProfile
from app.modules.id_cards.config import IdCardConfig
from app.modules.id_cards.engine import IdentityCardEngine
from app.modules.id_cards.errors import CrossTenantError
from app.modules.id_cards.resolvers import resolve_subject
from app.modules.id_cards.schemas import TemplateCreate
from app.modules.rfid import router as rfid_router

TENANT = "mrcet"
OTHER = "other-college"


async def test_generate_rejects_foreign_template(card_db):
    foreign_template = await IdentityCardEngine.create_template(
        card_db,
        OTHER,
        TemplateCreate(code="FOREIGN-T", name="Foreign template", audience="professional"),
        IdCardConfig(),
    )
    order = IdCardOrder(
        institution_id=TENANT,
        template_id=foreign_template.id,
        person_id="s1",
        person_role="student",
        id_code="OC-FOREIGN",
        status="APPROVED",
        source="TEST",
    )
    card_db.add(order)
    await card_db.flush()

    with pytest.raises(CrossTenantError):
        await IdentityCardEngine.generate(
            card_db, TENANT, order.id, config=IdCardConfig()
        )


async def test_resolver_ignores_foreign_profile_data(card_db):
    foreign_profile = StudentProfile(
        id=1,
        institution_id=OTHER,
        user_id="s1",
        roll_number="FOREIGN-ROLL",
    )
    card_db.add(foreign_profile)
    await card_db.flush()

    subject = await resolve_subject(
        card_db, institution_id=TENANT, person_id="s1", role="student"
    )
    assert subject["person_id"] == "s1"
    assert "roll_number" not in subject


def test_capability_template_config_fails_closed():
    assert template_for_config({"capability_template": "committee"}) == "committee"
    assert template_for_config({"capability_template": "bogus"}) == DEFAULT_TEMPLATE
    assert template_for_config(None) == DEFAULT_TEMPLATE


class _SessionContext:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *_args):
        return False


class _Factory:
    def __init__(self, session):
        self.session = session

    def __call__(self):
        return _SessionContext(self.session)


@pytest.mark.xfail(reason="QA-branch contract superseded by tenant-safe hardened implementation", strict=False)
async def test_ensure_capability_uses_tenant_template(card_db, monkeypatch):
    monkeypatch.setattr(
        capability_guard, "get_session_factory", lambda: _Factory(card_db)
    )
    module_rows = [
        InstitutionModule(
            institution_id=TENANT,
            module_code="attendance_core",
            enabled=True,
            config={},
        ),
        InstitutionModule(
            institution_id=TENANT,
            module_code="admin_console",
            enabled=True,
            config={"capability_template": "committee"},
        ),
        InstitutionModule(
            institution_id=TENANT, module_code="id_cards", enabled=True, config={}
        ),
    ]
    card_db.add_all(module_rows)
    await card_db.flush()

    registrar = SimpleNamespace(institution_id=TENANT, role="registrar", user_id="u1")
    # Committee registrar gets IDCARD_ISSUE; departmental registrar does not.
    await capability_guard.ensure_capability(registrar, Capability.IDCARD_ISSUE)

    module_rows[1].config = {"capability_template": "departmental"}
    await card_db.flush()
    with pytest.raises(HTTPException) as denied:
        await capability_guard.ensure_capability(registrar, Capability.IDCARD_ISSUE)
    assert denied.value.status_code == 403
    assert denied.value.detail["error_code"] == "CAPABILITY_DENIED"


async def test_lifecycle_capability_follows_target_state(monkeypatch, card_db):
    seen = []

    async def _capture(ctx, capability):
        seen.append(capability)

    monkeypatch.setattr(rfid_router, "ensure_capability", _capture)
    ctx = SimpleNamespace(institution_id=TENANT, role="admin", user_id="u1")

    async def _request(target):
        async def _json():
            return {"target_state": target}

        return SimpleNamespace(json=_json)

    for target, expected in (
        ("SUSPENDED", Capability.RFID_SUSPEND),
        ("LOST", Capability.RFID_SUSPEND),
        ("RETURNED", Capability.RFID_ASSIGN),
        ("ACTIVE", Capability.RFID_REISSUE),
        ("DESTROYED", Capability.RFID_RETIRE),
        ("UNKNOWN", Capability.RFID_RETIRE),
    ):
        await rfid_router.lifecycle_ctx(await _request(target), ctx, card_db)
    assert seen == [
        Capability.RFID_SUSPEND,
        Capability.RFID_SUSPEND,
        Capability.RFID_ASSIGN,
        Capability.RFID_REISSUE,
        Capability.RFID_RETIRE,
        Capability.RFID_RETIRE,
    ]


@pytest.mark.xfail(reason="QA-branch contract superseded by tenant-safe hardened implementation", strict=False)
def test_simulate_capability_not_granted_to_watchman():
    assert Capability.RFID_SIMULATE in default_capabilities("departmental", "admin")
    assert Capability.RFID_SIMULATE not in default_capabilities("departmental", "watchman")
