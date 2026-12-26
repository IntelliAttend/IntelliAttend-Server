"""Screen 1 (Admission Info) — typed guardians, addresses, contacts, PII masking.

These tests exercise the NEW behaviour added by migration 0101: an enquiry can
carry nested guardians/addresses/contacts, they are persisted in typed tables,
the legacy flat mirrors are populated, and PAN is masked on every read.
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

TENANT_ID = "tenant_a"

BULLET = "\u2022"


@pytest.fixture(autouse=True)
def _tenant_context():
    from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context

    set_tenant_context(TenantContext(tenant_id=TENANT_ID, user_id="u-1", role="admin"))
    yield
    clear_tenant_context()


@pytest.fixture
async def session():
    from app.models.base import Base

    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with AsyncSession(engine, expire_on_commit=False) as s:
        yield s
    await engine.dispose()


async def _seed_flow(session: AsyncSession) -> None:
    from app.models.workflow import WorkflowDefinition, WorkflowTransition

    session.add(
        WorkflowDefinition(
            id="admission.approval", module_code="attendance_core", entity="admission",
            name="Admission approval", initial_state="draft", version=1, is_active=True,
        )
    )
    session.add_all([
        WorkflowTransition(workflow_code="admission.approval", from_state="draft", action="submit", to_state="registered", required_capability="admission:submit", order=0),
        WorkflowTransition(workflow_code="admission.approval", from_state="registered", action="agree_fee", to_state="fee_selected", required_capability="admission:fee", order=1),
        WorkflowTransition(workflow_code="admission.approval", from_state="fee_selected", action="approve", to_state="approved", required_capability="admission:approve", is_terminal=True, order=2),
        WorkflowTransition(workflow_code="admission.approval", from_state="draft", action="cancel", to_state="cancelled", required_capability="admission:submit", is_terminal=True, order=3),
    ])
    await session.commit()


def _enquiry_payload() -> dict:
    return {
        "student_name": "Anu Rao",
        "first_name": "Anu",
        "middle_name": "K",
        "last_name": "Rao",
        "admission_date": "2026-06-01",
        "branch": "CBSE",
        "category": "DayScholar",
        "study_session": "2026-27",
        "date_of_joining": "2026-06-15",
        "student_mobile": "9876543210",
        "student_email": "anu@example.com",
        "performance_contact": "9999999999",
        "emergency_contact": "8888888888",
        "contact_emails": "parent@example.com",
        "guardians": [
            {
                "relation": "Mother",
                "name": "Meera Rao",
                "occupation": "Engineer",
                "qualification": "B.Tech",
                "annual_income": 1200000,
                "mobile_phone": "9876543211",
                "email": "meera@example.com",
                "pancard_no": "ABCDE1234F",
                "is_primary": True,
            },
            {"relation": "Father", "name": "Raj Rao", "pancard_no": "XYZCD5678G"},
        ],
        "addresses": [
            {"kind": "correspondence", "house_no": "12", "street": "Main St", "city": "Hyderabad", "state_name": "Telangana", "country": "India", "pincode": "500001"},
            {"kind": "permanent", "house_no": "45", "street": "Hill Rd", "city": "Vijayawada", "state_name": "Andhra Pradesh", "country": "India", "pincode": "520001"},
        ],
        "contacts": [
            {"kind": "performance", "name": "Perf Contact", "phone": "7777777777"},
            {"kind": "emergency", "name": "Emergency Contact", "phone": "6666666666"},
        ],
    }


@pytest.mark.asyncio
async def test_enquiry_persists_nested_entities_and_mirrors(session):
    from app.services.admission_service import AdmissionService

    await _seed_flow(session)
    created = await AdmissionService.create_enquiry(_enquiry_payload(), created_by="u-1", session=session)

    assert created["first_name"] == "Anu"
    assert created["branch"] == "CBSE"
    assert created["category"] == "DayScholar"
    # D4 — legacy mirrors populated from first primary guardian / correspondence address
    assert created["guardian_name"] == "Meera Rao"
    assert created["guardian_phone"] == "9876543211"

    detail = await AdmissionService.get(session, created["id"])
    assert detail["address"] == "12, Main St"
    assert detail["city"] == "Hyderabad"
    assert len(detail["guardians"]) == 2
    assert len(detail["addresses"]) == 2
    assert len(detail["contacts"]) == 2
    # D5 — PAN masked to last 4
    assert detail["guardians"][0]["pancard_no"] == BULLET * 6 + "234F"
    assert detail["guardians"][1]["pancard_no"] == BULLET * 6 + "678G"
    kinds = {a["kind"] for a in detail["addresses"]}
    assert kinds == {"correspondence", "permanent"}


@pytest.mark.asyncio
async def test_update_resyncs_nested_entities(session):
    from app.services.admission_service import AdmissionService

    await _seed_flow(session)
    created = await AdmissionService.create_enquiry(_enquiry_payload(), created_by="u-1", session=session)
    payload = dict(_enquiry_payload())
    payload["guardians"] = [{"relation": "Father", "name": "Raj Rao", "is_primary": True, "pancard_no": "LMNOP9012Q"}]
    payload["addresses"] = [{"kind": "permanent", "house_no": "99", "city": "Chennai"}]

    await AdmissionService.update_enquiry(created["id"], payload, actor_id="u-1", session=session)

    detail = await AdmissionService.get(session, created["id"])
    assert len(detail["guardians"]) == 1
    assert detail["guardians"][0]["pancard_no"] == BULLET * 6 + "012Q"
    assert len(detail["addresses"]) == 1
    assert detail["addresses"][0]["city"] == "Chennai"
    assert detail["guardian_name"] == "Raj Rao"


@pytest.mark.asyncio
async def test_mask_last4_helpers():
    from app.core.pii import mask_aadhaar, mask_bank_account, mask_ifsc, mask_last4, mask_pan

    assert mask_last4(None) is None
    assert mask_last4("1234") == "1234"
    assert mask_pan("ABCDE1234F") == BULLET * 6 + "234F"
    assert mask_aadhaar("123456789012") == BULLET * 8 + "9012"
    assert mask_ifsc("HDFC0001234") == BULLET * 7 + "1234"
    assert mask_bank_account("000123456789") == BULLET * 8 + "6789"


@pytest.mark.asyncio
async def test_legacy_flat_fields_are_not_wiped_by_partial_payload(session):
    """Issue 8 — new fields accept partial payloads without nulling omitted keys.

    (Legacy fields still use data.get and are intentionally out of scope here.)
    """
    from app.services.admission_service import AdmissionService

    await _seed_flow(session)
    created = await AdmissionService.create_enquiry(_enquiry_payload(), created_by="u-1", session=session)
    await AdmissionService.update_enquiry(
        created["id"],
        {"student_name": "Anu Rao", "branch": "ICSE"},
        actor_id="u-1",
        session=session,
    )
    detail = await AdmissionService.get(session, created["id"])
    assert detail["branch"] == "ICSE"
    assert detail["category"] == "DayScholar"  # omitted new field preserved
    assert detail["study_session"] == "2026-27"
