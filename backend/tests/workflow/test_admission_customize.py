"""Admission customizer: change admission number, placement and service context."""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.base import Base

TENANT_ID = "tenant_a"


@pytest.fixture(autouse=True)
def _tenant_context():
    from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context

    set_tenant_context(TenantContext(tenant_id=TENANT_ID, user_id="u-1", role="admin"))
    yield
    clear_tenant_context()


async def _seed(monkeypatch):
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr("app.services.admission_service.get_session_factory", lambda: factory)

    from app.models.academic_term import AcademicTerm
    from app.models.admission import Admission
    from app.models.department import Department, Program, Section
    from app.models.fee import (
        FeeAgreement,
        FeeAgreementLine,
        FeeFirm,
        FeeHead,
        FeeStructure,
        FeeStructureLine,
    )
    from app.models.office_use import StudentOfficeUse
    from app.models.student_profile import StudentProfile
    from app.models.user import User

    async with factory() as session:
        session.add(Department(id="dept-1", institution_id=TENANT_ID, name="School", code="SCH"))
        session.add(Program(id="prog-1", institution_id=TENANT_ID, department_id="dept-1", name="Grade 1", code="G1", duration_years=1))
        session.add(Program(id="prog-2", institution_id=TENANT_ID, department_id="dept-1", name="Grade 2", code="G2", duration_years=1))
        session.add(Program(id="prog-missing", institution_id=TENANT_ID, department_id="dept-1", name="No fees course", code="GX", duration_years=1))
        session.add(AcademicTerm(
            id="term-1", institution_id=TENANT_ID, code="T1", name="2027-28 Term 1",
            academic_year="2027-28", semester="Term 1", term_scheme="semester",
            source="confirmed", status="active",
        ))
        session.add_all([
            Section(id="sec-1", institution_id=TENANT_ID, program_id="prog-1", name="A", class_level="Grade 1", academic_year="2027-28", semester="Term 1", term_id="term-1"),
            Section(id="sec-2", institution_id=TENANT_ID, program_id="prog-1", name="B", class_level="Grade 1", academic_year="2027-28", semester="Term 1", term_id="term-1"),
            Section(id="sec-3", institution_id=TENANT_ID, program_id="prog-1", name="C", class_level="Grade 2", academic_year="2027-28", semester="Term 1", term_id="term-1"),
        ])
        session.add(User(
            id="stu-1", institution_id=TENANT_ID, email="asha@example.com", role="student",
            name="Asha Rao", auth_status="active", is_active=True,
        ))
        session.add(StudentProfile(
            user_id="stu-1", institution_id=TENANT_ID, roll_number="ADM-1",
            class_level="Grade 1", section_id="sec-1", program_id="prog-1",
            department_id="dept-1", admission_type="Regular", category="DayScholar",
        ))
        from datetime import UTC, datetime

        session.add(Admission(
            id="adm-1", institution_id=TENANT_ID, application_no="APP-1",
            admission_no="ADM-1", state="student", student_name="Asha Rao",
            programme_id="prog-1", section_id="sec-1", class_level="Grade 1",
            academic_year="2027-28", term_id="term-1", admission_type="Regular",
            category="DayScholar", roll_number="ADM-1", student_id="stu-1",
            fee_structure_id="fs-base",
            guardian_name="Old Guardian", guardian_phone="9876543210",
            guardian_phone_verified_at=datetime.now(UTC),
        ))
        session.add(Admission(
            id="adm-2", institution_id=TENANT_ID, application_no="APP-2",
            admission_no="ADM-2", state="student", student_name="Other Student",
            programme_id="prog-1", section_id="sec-1", class_level="Grade 1",
            academic_year="2027-28", admission_type="Regular", category="DayScholar",
            roll_number="ADM-2",
        ))
        session.add(StudentOfficeUse(
            admission_id="adm-1", institution_id=TENANT_ID, student_id="stu-1",
            hostel_allotted=False, transport_allotted=False,
        ))

        # Fee catalogue: a generic base structure, a Transport-specific structure,
        # a structure for another course, and an active agreement on the base one.
        session.add(FeeFirm(id="firm-1", institution_id=TENANT_ID, code="SHANTINIKETAN", name="Shantiniketan"))
        session.add_all([
            FeeHead(id="head-tui", institution_id=TENANT_ID, firm_id="firm-1", code="tui", name="Tuition"),
            FeeHead(id="head-bus", institution_id=TENANT_ID, firm_id="firm-1", code="bus", name="Bus Fee"),
            FeeHead(id="head-g2", institution_id=TENANT_ID, firm_id="firm-1", code="g2", name="Grade 2 Fee"),
        ])
        session.add_all([
            FeeStructure(id="fs-base", institution_id=TENANT_ID, code="BASE-2728", name="Base", programme_id="prog-1", service=None, academic_year="2027-28", is_active=True),
            FeeStructure(id="fs-transport", institution_id=TENANT_ID, code="TRANSPORT-2728", name="Transport", programme_id="prog-1", service="Transport", academic_year="2027-28", is_active=True),
            FeeStructure(id="fs-prog2", institution_id=TENANT_ID, code="G2-2728", name="Grade 2", programme_id="prog-2", service=None, academic_year="2027-28", is_active=True),
        ])
        session.add_all([
            FeeStructureLine(id="fsl-base-1", institution_id=TENANT_ID, structure_id="fs-base", head_id="head-tui", amount=1000),
            FeeStructureLine(id="fsl-trans-1", institution_id=TENANT_ID, structure_id="fs-transport", head_id="head-tui", amount=1000),
            FeeStructureLine(id="fsl-trans-2", institution_id=TENANT_ID, structure_id="fs-transport", head_id="head-bus", amount=500),
            FeeStructureLine(id="fsl-g2-1", institution_id=TENANT_ID, structure_id="fs-prog2", head_id="head-g2", amount=2000),
        ])
        session.add(FeeAgreement(
            id="agr-base", institution_id=TENANT_ID, student_id="stu-1", structure_id="fs-base",
            admission_id="adm-1", academic_year="2027-28", status="active", agreed_total=1000,
        ))
        session.add(FeeAgreementLine(
            id="agrl-base-1", institution_id=TENANT_ID, agreement_id="agr-base", head_id="head-tui", agreed_amount=1000,
        ))
        await session.commit()
    return engine, factory


@pytest.mark.asyncio
async def test_customize_enrolled_admission_syncs_profile_and_facilities(monkeypatch):
    engine, factory = await _seed(monkeypatch)
    from app.models.admission import Admission
    from app.models.office_use import StudentOfficeUse
    from app.models.student_profile import StudentProfile
    from app.services.admission_service import AdmissionError, AdmissionService

    try:
        updated = await AdmissionService.customize(
            "adm-1",
            {
                "admission_no": "ADM-9",
                "section_id": "sec-2",
                "category": "Transport",
                "office_use": {
                    "hostel_allotted": False,
                    "transport_allotted": True,
                    "bus_route": "Route 4",
                    "stage": "Stage 2",
                },
            },
            actor_id="u-1",
        )
        assert updated["admission_no"] == "ADM-9"
        assert updated["roll_number"] == "ADM-9"  # followed the admission number
        assert updated["section_id"] == "sec-2"
        assert updated["category"] == "Transport"
        assert updated["office_use"]["transport_allotted"] is True
        assert updated["office_use"]["bus_route"] == "Route 4"

        async with factory() as session:
            admission = (await session.execute(select(Admission).where(Admission.id == "adm-1"))).scalar_one()
            profile = (await session.execute(select(StudentProfile).where(StudentProfile.user_id == "stu-1"))).scalar_one()
            office = (await session.execute(select(StudentOfficeUse).where(StudentOfficeUse.admission_id == "adm-1"))).scalar_one()
            assert admission.admission_no == "ADM-9"
            assert admission.roll_number == "ADM-9"
            assert profile.roll_number == "ADM-9"
            assert profile.section_id == "sec-2"
            assert profile.category == "Transport"
            assert office.transport_allotted is True
            assert office.hostel_allotted is False
            assert office.stage == "Stage 2"

        # duplicate admission number is refused
        with pytest.raises(AdmissionError, match="already in use"):
            await AdmissionService.customize("adm-1", {"admission_no": "ADM-2"})

        # a section from another class is refused
        with pytest.raises(AdmissionError, match="is for class"):
            await AdmissionService.customize("adm-1", {"section_id": "sec-3"})
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_full_edit_works_for_enrolled_student_and_syncs_profile(monkeypatch):
    engine, factory = await _seed(monkeypatch)
    from app.models.admission import Admission
    from app.models.fee import FeeAgreement
    from app.models.student_profile import StudentProfile
    from app.models.user import User
    from app.services.admission_service import AdmissionService

    try:
        updated = await AdmissionService.edit_existing(
            "adm-1",
            {
                "student_name": "Asha Rao Updated",
                "admission_no": "ADM-7",
                "roll_number": "ROLL-7",
                "first_name": "Asha",
                "last_name": "Rao",
                "guardian_name": "New Guardian",
                "guardian_phone": "9876543210",
                "dob": None,
                "gender": None,
                "category": "Transport",
                "admission_type": "Regular",
                "academic_year": "2027-28",
                "class_level": "Grade 1",
                "programme_id": "prog-1",
                "section_id": "sec-2",
                "term_id": "term-1",
                "office_use": {
                    "admission_status": "Admitted",
                    "hostel_allotted": False,
                    "transport_allotted": True,
                    "bus_route": "Route 7",
                    "stage": "Stage 3",
                    "remarks": [],
                },
            },
            actor_id="u-1",
        )
        assert updated["student_name"] == "Asha Rao Updated"
        assert updated["admission_no"] == "ADM-7"
        assert updated["roll_number"] == "ROLL-7"
        assert updated["guardian_name"] == "New Guardian"  # verified-identity lock bypassed for admin edit
        assert updated["office_use"]["bus_route"] == "Route 7"

        async with factory() as session:
            admission = (await session.execute(select(Admission).where(Admission.id == "adm-1"))).scalar_one()
            profile = (await session.execute(select(StudentProfile).where(StudentProfile.user_id == "stu-1"))).scalar_one()
            user = (await session.execute(select(User).where(User.id == "stu-1"))).scalar_one()
            assert admission.section_id == "sec-2"
            assert profile.roll_number == "ROLL-7"
            assert profile.section_id == "sec-2"
            assert profile.category == "Transport"
            assert user.name == "Asha Rao Updated"
            assert admission.application_no == "APP-1"
            assert admission.fee_structure_id == "fs-transport"

            agreements = (await session.execute(
                select(FeeAgreement).where(FeeAgreement.student_id == "stu-1", FeeAgreement.academic_year == "2027-28")
            )).scalars().all()
            by_status = {a.status: a for a in agreements}
            assert by_status["superseded"].id == "agr-base"
            assert by_status["active"].structure_id == "fs-transport"
            assert float(by_status["active"].agreed_total) == 1500.0
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_course_change_switches_fee_structure_and_rejects_missing(monkeypatch):
    engine, factory = await _seed(monkeypatch)
    from app.models.admission import Admission
    from app.models.fee import FeeAgreement
    from app.services.admission_service import AdmissionError, AdmissionService

    try:
        # Changing the course (programme) auto-resolves the matching fee
        # structure (Grade 2) and replaces the active agreement.
        payload = {
            "student_name": "Asha Rao",
            "admission_no": "ADM-1",
            "roll_number": "ADM-1",
            "category": "DayScholar",
            "admission_type": "Regular",
            "academic_year": "2027-28",
            "class_level": "Grade 1",
            "programme_id": "prog-2",
            "section_id": None,
            "term_id": "term-1",
            "fee_structure_id": "fs-base",  # stale selection in the form
            "office_use": {"hostel_allotted": False, "transport_allotted": False},
        }
        updated = await AdmissionService.edit_existing("adm-1", payload, actor_id="u-1")
        assert updated["programme_id"] == "prog-2"
        assert updated["fee_structure_id"] == "fs-prog2"
        assert updated["application_no"] == "APP-1"

        async with factory() as session:
            active = (await session.execute(
                select(FeeAgreement).where(
                    FeeAgreement.student_id == "stu-1",
                    FeeAgreement.status == "active",
                    FeeAgreement.academic_year == "2027-28",
                )
            )).scalars().all()
            assert len(active) == 1
            assert active[0].structure_id == "fs-prog2"
            assert float(active[0].agreed_total) == 2000.0

        # Course with no matching fee structure is refused instead of keeping
        # the old fee amount.
        with pytest.raises(AdmissionError, match="No fee structure matches"):
            await AdmissionService.edit_existing(
                "adm-1",
                {**payload, "programme_id": "prog-missing", "fee_structure_id": updated["fee_structure_id"]},
                actor_id="u-1",
            )

        # Application number is immutable even if a caller sends it.
        with pytest.raises(AdmissionError, match="Application number cannot be changed"):
            await AdmissionService.edit_existing(
                "adm-1",
                {**payload, "fee_structure_id": updated["fee_structure_id"], "application_no": "APP-HACK"},
                actor_id="u-1",
            )

        async with factory() as session:
            admission = (await session.execute(select(Admission).where(Admission.id == "adm-1"))).scalar_one()
            assert admission.application_no == "APP-1"
            assert admission.programme_id == "prog-2"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_transport_facility_switches_fee_even_for_day_scholar(monkeypatch):
    engine, factory = await _seed(monkeypatch)
    from app.models.fee import FeeAgreement
    from app.services.admission_service import AdmissionService

    try:
        updated = await AdmissionService.edit_existing(
            "adm-1",
            {
                "student_name": "Asha Rao",
                "admission_no": "ADM-1",
                "roll_number": "ADM-1",
                "category": "DayScholar",
                "admission_type": "Regular",
                "academic_year": "2027-28",
                "class_level": "Grade 1",
                "programme_id": "prog-1",
                "section_id": "sec-1",
                "term_id": "term-1",
                "fee_structure_id": "fs-base",
                "office_use": {
                    "hostel_allotted": False,
                    "transport_allotted": True,
                    "bus_route": "Route 1",
                    "stage": "Stage 1",
                },
            },
            actor_id="u-1",
        )
        assert updated["category"] == "DayScholar"
        assert updated["fee_structure_id"] == "fs-transport"
        assert updated["office_use"]["transport_allotted"] is True

        async with factory() as session:
            active = (await session.execute(
                select(FeeAgreement).where(
                    FeeAgreement.student_id == "stu-1",
                    FeeAgreement.status == "active",
                    FeeAgreement.academic_year == "2027-28",
                )
            )).scalars().all()
            assert len(active) == 1
            assert active[0].structure_id == "fs-transport"
            assert float(active[0].agreed_total) == 1500.0
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_admin_edit_locks_refuse_locked_changes_and_allow_unlocked(monkeypatch):
    engine, factory = await _seed(monkeypatch)
    from app.core.settings import get_setting as real_get_setting
    from app.services import admission_service
    from app.services.admission_service import AdmissionService, AdmissionStateError

    async def fake_get_setting(key, *, session=None, institution_id=None):
        if key == "admission_edit_locks":
            return {"admission_number": True, "medical": True, "fee_record": True}
        return await real_get_setting(key, session=session, institution_id=institution_id)

    monkeypatch.setattr(admission_service, "get_setting", fake_get_setting)

    base = {
        "student_name": "Asha Rao",
        "admission_no": "ADM-1",
        "roll_number": "ADM-1",
        "academic_year": "2027-28",
        "class_level": "Grade 1",
        "programme_id": "prog-1",
        "section_id": "sec-1",
        "term_id": "term-1",
        "category": "DayScholar",
        "fee_structure_id": "fs-base",
        "remarks": "Unchanged office note",
    }
    try:
        with pytest.raises(AdmissionStateError, match="Admission number is locked"):
            await AdmissionService.edit_existing("adm-1", {**base, "admission_no": "ADM-99"})

        with pytest.raises(AdmissionStateError, match="Medical is locked"):
            await AdmissionService.edit_existing("adm-1", {**base, "medical_notes": "New allergy"})

        with pytest.raises(AdmissionStateError, match="Fee record is locked"):
            await AdmissionService.edit_existing("adm-1", {**base, "fee_structure_id": "fs-prog2"})

        # Unchanged locked fields plus an unlocked change succeed.
        updated = await AdmissionService.edit_existing("adm-1", {**base, "remarks": "Updated office note"})
        assert updated["admission_no"] == "ADM-1"
        assert updated["fee_structure_id"] == "fs-base"

        # Customize is also bound by the same locks.
        with pytest.raises(AdmissionStateError, match="Admission number is locked"):
            await AdmissionService.customize("adm-1", {"admission_no": "ADM-42"})
    finally:
        await engine.dispose()
