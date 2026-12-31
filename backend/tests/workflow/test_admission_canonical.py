"""Canonical admission write model: flat input -> typed rows + derived mirrors."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.models import Base
from app.models.additional_info import StudentAdditionalInfo
from app.models.admission import Admission
from app.models.admission_info import StudentAddress, StudentGuardian
from app.services.admission_backfill import backfill_legacy_admissions
from app.services.admission_canonical import normalize_admission_payload


def test_normalize_promotes_flat_fields_but_respects_explicit_typed_rows():
    flat = {
        "guardian_name": "Father Name", "guardian_relation": "Father",
        "guardian_phone": "9876543210", "address": "Main Street", "city": "Nandyal",
    }
    out = normalize_admission_payload(flat)
    assert out["guardians"] == [{
        "name": "Father Name", "relation": "Father", "mobile_phone": "9876543210",
        "email": None, "occupation": None, "is_primary": True,
    }]
    assert out["addresses"] == [{"kind": "correspondence", "street": "Main Street", "city": "Nandyal", "state_name": None, "pincode": None}]

    cleared = normalize_admission_payload({**flat, "guardians": [], "addresses": []})
    assert cleared["guardians"] == [] and cleared["addresses"] == []


def test_backfill_hydrates_father_mother_address_and_additional_info_idempotently():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    with engine.begin() as conn:
        Base.metadata.create_all(conn)
    try:
        with Session(engine) as session:
            session.add(Admission(
                id="adm-legacy", institution_id="shantiniketan", application_no="APP-1",
                admission_no="SS198", state="student", student_name="AMBATI SRI NEHA",
                guardian_name="AMBATI.MAHESWAR REDDY", guardian_relation="Father",
                guardian_phone="9063563047", address="ANUPUR", city="ANUPUR",
                onboarding_attestations={
                    "father_name": "AMBATI.MAHESWAR REDDY",
                    "mother_name": "A.MAHENOOR",
                    "source_record": {"Aadhaar Card No": "460239141293", "2nd Lang": "Telugu"},
                },
            ))
            session.commit()
            counts = backfill_legacy_admissions(session)
            session.commit()
            assert counts == {"guardians": 2, "addresses": 1, "additional_info": 1}

            guardians = session.scalars(
                select(StudentGuardian).where(StudentGuardian.admission_id == "adm-legacy")
            ).all()
            assert {(g.relation, g.name, g.is_primary) for g in guardians} == {
                ("Father", "AMBATI.MAHESWAR REDDY", True),
                ("Mother", "A.MAHENOOR", False),
            }
            assert next(g for g in guardians if g.relation == "Father").mobile_phone == "9063563047"

            addr = session.scalar(select(StudentAddress).where(StudentAddress.admission_id == "adm-legacy"))
            assert (addr.street, addr.city, addr.kind) == ("ANUPUR", "ANUPUR", "correspondence")
            addl = session.scalar(select(StudentAdditionalInfo).where(StudentAdditionalInfo.admission_id == "adm-legacy"))
            assert addl.aadhaar_card_no == "460239141293" and addl.second_language == "Telugu"

            # mirrors equal canonical primary
            admission = session.get(Admission, "adm-legacy")
            assert (admission.guardian_name, admission.guardian_relation, admission.guardian_phone) == (
                "AMBATI.MAHESWAR REDDY", "Father", "9063563047"
            )

            # second run is a no-op
            assert backfill_legacy_admissions(session) == {"guardians": 0, "addresses": 0, "additional_info": 0}
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_create_and_edit_use_canonical_typed_rows_and_mirrors(monkeypatch):
    from app.services.admission_service import AdmissionService
    from tests.workflow.test_admission_customize import _seed

    engine, factory = await _seed(monkeypatch)
    async def fake_workflow_start(**kwargs):
        return {"id": "wf-test"}
    monkeypatch.setattr("app.services.admission_service.WorkflowEngine.start", fake_workflow_start)
    try:
        created = await AdmissionService.create_enquiry({
            "student_name": "Canonical Child",
            "guardian_name": "Flat Father", "guardian_relation": "Father",
            "guardian_phone": "9000000001", "address": "Main Street", "city": "Nandyal",
        }, created_by="u-1")
        assert created["guardian_name"] == "Flat Father"
        async with factory() as session:
            detail = await AdmissionService.get(session, created["id"])
            assert detail["address"] == "Main Street" and detail["city"] == "Nandyal"
            rows = (await session.execute(
                select(StudentGuardian).where(StudentGuardian.admission_id == created["id"])
            )).scalars().all()
            assert [(g.name, g.relation, g.mobile_phone, g.is_primary) for g in rows] == [
                ("Flat Father", "Father", "9000000001", True)
            ]
            addrs = (await session.execute(
                select(StudentAddress).where(StudentAddress.admission_id == created["id"])
            )).scalars().all()
            assert [(a.kind, a.street, a.city) for a in addrs] == [("correspondence", "Main Street", "Nandyal")]

        # Edit with canonical typed guardians (Father + Mother) -> mirrors follow primary
        updated = await AdmissionService.edit_existing(created["id"], {
            "student_name": "Canonical Child",
            "guardians": [
                {"name": "Flat Father", "relation": "Father", "mobile_phone": "9000000001", "is_primary": True},
                {"name": "The Mother", "relation": "Mother", "mobile_phone": "9000000002", "is_primary": False},
            ],
            "addresses": [{"kind": "correspondence", "street": "New Street", "city": "Hyderabad"}],
        }, actor_id="u-1")
        assert len(updated["guardians"]) == 2
        assert updated["guardian_name"] == "Flat Father"
        assert updated["address"] == "New Street" and updated["city"] == "Hyderabad"
    finally:
        await engine.dispose()
