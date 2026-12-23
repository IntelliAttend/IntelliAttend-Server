"""STUDENT-001/002/003: dates, emails and admission placement integrity."""

from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.services.admission_service import AdmissionError, AdmissionService


def test_future_dob_rejected():
    from app.core.time import tenant_today
    from app.modules.admissions.schemas import AdmissionCreate
    from app.modules.students.schemas import CreateStudentRequest
    future = tenant_today() + timedelta(days=1)
    with pytest.raises(ValidationError):
        CreateStudentRequest(
            roll_number="R1", name="Test User", email="test@example.com", dob=future
        )
    with pytest.raises(ValidationError):
        AdmissionCreate(student_name="Test User", dob=future)


def test_past_dob_accepted():
    from app.modules.students.schemas import CreateStudentRequest

    model = CreateStudentRequest(
        roll_number="R1", name="Test User", email="test@example.com",
        dob=date.today() - timedelta(days=365 * 10),
    )
    assert model.dob < date.today()


def test_malformed_emails_rejected():
    from app.modules.admissions.schemas import PublicAdmissionApply
    from app.modules.students.schemas import CreateStudentRequest

    with pytest.raises(ValidationError):
        CreateStudentRequest(roll_number="R1", name="Test User", email="not-an-email")
    with pytest.raises(ValidationError):
        PublicAdmissionApply(student_name="Test User", guardian_email="bad@@example")


def test_guardian_email_validated_in_nested_schema():
    from app.modules.admissions.schemas import AdmissionCreate, StudentGuardianCreate

    with pytest.raises(ValidationError):
        AdmissionCreate(
            student_name="Test User",
            guardians=[StudentGuardianCreate(name="Parent", email="oops")],
        )


class _FakeSession:
    def __init__(self, rows):
        self.rows = rows

    async def get(self, model, ident):
        return self.rows.get((model.__name__, ident))


def _admission(**kwargs):
    base = dict(
        programme_id="prog-1", section_id="sec-1", batch_id=1,
        guardian_email="parent@example.com",
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


@pytest.mark.asyncio
async def test_enrolment_rejects_batch_from_other_programme():
    from app.models.admission_batch import AdmissionBatch
    from app.models.department import Program, Section

    rows = {
        ("AdmissionBatch", 1): SimpleNamespace(program_id="prog-other"),
        ("Section", "sec-1"): SimpleNamespace(program_id="prog-1"),
        ("Program", "prog-1"): SimpleNamespace(department_id="dept-1"),
    }
    with pytest.raises(AdmissionError, match="BATCH_PROGRAMME_MISMATCH"):
        await AdmissionService._validate_enrolment_placement(_FakeSession(rows), _admission())


@pytest.mark.asyncio
async def test_enrolment_rejects_section_from_other_programme():
    from app.models.admission_batch import AdmissionBatch
    from app.models.department import Program, Section

    rows = {
        ("AdmissionBatch", 1): SimpleNamespace(program_id="prog-1"),
        ("Section", "sec-1"): SimpleNamespace(program_id="prog-other"),
    }
    with pytest.raises(AdmissionError, match="SECTION_PROGRAMME_MISMATCH"):
        await AdmissionService._validate_enrolment_placement(_FakeSession(rows), _admission())


@pytest.mark.asyncio
async def test_enrolment_returns_department_from_programme():
    from app.models.admission_batch import AdmissionBatch
    from app.models.department import Program, Section

    rows = {
        ("AdmissionBatch", 1): SimpleNamespace(program_id="prog-1"),
        ("Section", "sec-1"): SimpleNamespace(program_id="prog-1"),
        ("Program", "prog-1"): SimpleNamespace(department_id="dept-1"),
    }
    dept = await AdmissionService._validate_enrolment_placement(
        _FakeSession(rows), _admission()
    )
    assert dept == "dept-1"
