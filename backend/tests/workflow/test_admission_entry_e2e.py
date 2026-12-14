"""End-to-end admission entry test: UI payload shape -> service -> DB -> read back.

Covers E6 medical, E7 siblings, E8 office use, E9 documents, D1 family photos, E10a notes.
"""

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

TENANT_ID = "tenant_a"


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
    session.add(WorkflowDefinition(
        id="admission.approval", module_code="attendance_core", entity="admission",
        name="Admission approval", initial_state="draft", version=1, is_active=True,
    ))
    session.add_all([
        WorkflowTransition(workflow_code="admission.approval", from_state="draft", action="submit", to_state="registered", required_capability="admission:submit", order=0),
        WorkflowTransition(workflow_code="admission.approval", from_state="registered", action="agree_fee", to_state="fee_agreed", required_capability="admission:fee", order=1),
        WorkflowTransition(workflow_code="admission.approval", from_state="fee_agreed", action="approve", to_state="approved", required_capability="admission:approve", order=2),
    ])
    await session.commit()


def _payload():
    return {
        "student_name": "Test Student",
        "first_name": "Test",
        "last_name": "Student",
        "medical_note": {"notes": "Asthma mild"},
        "medical_observations": [
            {"observed_on": "2026-06-01", "obs_type": "Height", "result": "140cm"},
        ],
        "illness_records": [
            {"recorded_on": "2026-06-02", "recorded_at": "10:30", "reported_by": "Nurse", "illness_details": "Cold", "treatment_details": "Rest", "further_details": "None", "attachments": []},
        ],
        "office_use": {
            "admission_status": "Admitted",
            "hostel_allotted": True,
            "transport_allotted": False,
            "bus_route": "R1",
            "stage": "Stage 1",
            "special_care": "None",
            "declaration": "Yes",
            "special_observations": "Obs",
            "special_instructions": "Inst",
            "fee_adjustments": "0",
            "remarks": ["r1", "r2", "r3", "r4", "r5"],
            "flags": [
                {"particular": "ID Card", "kind": "approval", "approved": True, "approval_date": "2026-06-03", "issued_date": "2026-06-04", "collected": False, "collected_date": None, "remarks": "ok"},
            ],
        },
        "documents": [
            {"received_on": "2026-06-01", "document_title": "Student Aadhaar", "doc_type": "Student Aadhaar", "received_by": "Admin", "doc_location": "BIN1", "collected_by": "Parent", "remarks": "ok", "attachment_key": "admissions/x/documents/a.pdf", "attachment_name": "a.pdf", "size_bytes": 123, "returned_on": None, "returned_by": None, "signature_thumb_taken": True},
        ],
        "family_photos": [
            {"attachment_key": "admissions/x/family-photos/p.jpg", "attachment_name": "p.jpg", "content_type": "image/jpeg", "size_bytes": 456, "sha256": "abc123", "caption": "Family"},
        ],
        "siblings": [
            {"name": "Sibling One", "relation": "Sister", "course_studying": "Grade 5", "institution": "ABC School"},
        ],
        "notes": [
            {"note_text": "First note"},
        ],
    }


@pytest.mark.asyncio
async def test_admission_entry_full_round_trip(session):
    from app.models.document import StudentDocument
    from app.models.family_photo import StudentFamilyPhoto
    from app.models.medical_record import (
        StudentIllnessRecord,
        StudentMedicalNote,
        StudentMedicalObservation,
    )
    from app.models.office_use import StudentOfficeFlag, StudentOfficeUse
    from app.models.sibling import StudentSibling
    from app.models.student_note import StudentNote
    from app.services.admission_service import AdmissionService

    await _seed_flow(session)
    payload = _payload()
    # Attachment keys are now bound to the admission's own tenanted prefix;
    # this round-trip test does not exercise object storage, so leave them unset.
    payload["documents"][0]["attachment_key"] = None
    payload["family_photos"][0]["attachment_key"] = None
    created = await AdmissionService.create_enquiry(payload, created_by="u-1", session=session)
    aid = created["id"]

    detail = await AdmissionService.get(session, aid)
    assert detail is not None
    # Medical
    assert detail["medical_note"]["notes"] == "Asthma mild"
    assert len(detail["medical_observations"]) == 1
    assert detail["medical_observations"][0]["obs_type"] == "Height"
    assert len(detail["illness_records"]) == 1
    assert detail["illness_records"][0]["reported_by"] == "Nurse"
    # Office use
    assert detail["office_use"]["admission_status"] == "Admitted"
    assert detail["office_use"]["hostel_allotted"] is True
    assert detail["office_use"]["remarks"] == ["r1", "r2", "r3", "r4", "r5"]
    assert len(detail["office_use"]["flags"]) == 1
    assert detail["office_use"]["flags"][0]["particular"] == "ID Card"
    # Documents
    assert len(detail["documents"]) == 1
    assert detail["documents"][0]["document_title"] == "Student Aadhaar"
    assert detail["documents"][0]["signature_thumb_taken"] is True
    # Family photos
    assert len(detail["family_photos"]) == 1
    assert detail["family_photos"][0]["attachment_name"] == "p.jpg"
    # Siblings
    assert len(detail["siblings"]) == 1
    assert detail["siblings"][0]["name"] == "Sibling One"
    # Notes
    assert len(detail["notes"]) == 1
    assert detail["notes"][0]["note_text"] == "First note"

    # Verify DB rows exist (back-and-forth to database)
    assert (await session.execute(select(StudentMedicalNote).where(StudentMedicalNote.admission_id == aid))).scalar_one_or_none() is not None
    assert len((await session.execute(select(StudentMedicalObservation).where(StudentMedicalObservation.admission_id == aid))).scalars().all()) == 1
    assert len((await session.execute(select(StudentIllnessRecord).where(StudentIllnessRecord.admission_id == aid))).scalars().all()) == 1
    assert (await session.execute(select(StudentOfficeUse).where(StudentOfficeUse.admission_id == aid))).scalar_one_or_none() is not None
    assert len((await session.execute(select(StudentOfficeFlag).where(StudentOfficeFlag.admission_id == aid))).scalars().all()) == 1
    assert len((await session.execute(select(StudentDocument).where(StudentDocument.admission_id == aid))).scalars().all()) == 1
    assert len((await session.execute(select(StudentFamilyPhoto).where(StudentFamilyPhoto.admission_id == aid))).scalars().all()) == 1
    assert len((await session.execute(select(StudentSibling).where(StudentSibling.admission_id == aid))).scalars().all()) == 1
    assert len((await session.execute(select(StudentNote).where(StudentNote.admission_id == aid))).scalars().all()) == 1


@pytest.mark.asyncio
async def test_admission_entry_update_replaces_child_lists(session):
    from app.services.admission_service import AdmissionService

    await _seed_flow(session)
    payload = _payload()
    # Attachment keys are now bound to the admission's own tenanted prefix;
    # this round-trip test does not exercise object storage, so leave them unset.
    payload["documents"][0]["attachment_key"] = None
    payload["family_photos"][0]["attachment_key"] = None
    created = await AdmissionService.create_enquiry(payload, created_by="u-1", session=session)
    aid = created["id"]

    # Update: replace siblings, add another note (append-only), replace observations
    updated_payload = _payload()
    updated_payload["documents"][0]["attachment_key"] = None
    updated_payload["family_photos"][0]["attachment_key"] = None
    updated_payload["siblings"] = [{"name": "New Sib", "relation": "Brother", "course_studying": "", "institution": ""}]
    updated_payload["medical_observations"] = []
    updated_payload["notes"] = [{"note_text": "Second note"}]  # append-only: should add
    await AdmissionService.update_enquiry(aid, updated_payload, actor_id="u-1", session=session)

    detail = await AdmissionService.get(session, aid)
    assert len(detail["siblings"]) == 1
    assert detail["siblings"][0]["name"] == "New Sib"
    assert len(detail["medical_observations"]) == 0
    # notes append-only: first + second
    assert len(detail["notes"]) == 2
    assert {n["note_text"] for n in detail["notes"]} == {"First note", "Second note"}
