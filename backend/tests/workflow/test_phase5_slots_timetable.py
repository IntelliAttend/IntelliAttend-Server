"""Phase 5: slots are the components a timetable is built from."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.settings import InvalidSettingValueError, _validate_class_levels
from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context
from app.models.base import Base
from app.modules.institution_settings.router import ALLOWED as SETTINGS_ALLOWED
from app.modules.sections.schemas import CreateSectionRequest, SectionResponse
from app.modules.timetable import service as timetable_service
from app.modules.timetable.schemas import TimetableSlotCreate
from app.services.academic.slot_definition_service import SlotDefinitionService

TENANT = "phase5_slots_tenant"


@pytest.fixture(autouse=True)
def _tenant_context():
    set_tenant_context(TenantContext(tenant_id=TENANT, user_id="u-1", role="admin"))
    yield
    clear_tenant_context()


@pytest.fixture
async def session():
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


async def test_slot_definitions_persist_with_types_and_durations(
    session: AsyncSession, monkeypatch
) -> None:
    # The service opens its own session factory internally; point it at the
    # in-memory engine so this regression test needs no PostgreSQL.
    def fake_factory():
        class _Ctx:
            async def __aenter__(self):
                return session
            async def __aexit__(self, *args):
                return None
        return lambda: _Ctx()

    monkeypatch.setattr("app.core.database.get_session_factory", fake_factory)
    slots = [
        {"period_number": 1, "period_name": "Period 1", "start": "09:30", "end": "10:20",
         "is_break": False, "slot_type": "regular", "sort_order": 1},
        {"period_number": 2, "period_name": "Lab (3 hours)", "start": "15:30", "end": "18:30",
         "is_break": False, "slot_type": "lab", "sort_order": 2},
        {"period_number": 3, "period_name": "LUNCH BREAK", "start": "12:10", "end": "12:50",
         "is_break": True, "slot_type": "break", "sort_order": 3},
    ]
    ids = await SlotDefinitionService.save_definitions(TENANT, slots)
    assert len(ids) == 3
    stored = await SlotDefinitionService.get_definitions(TENANT)
    by_type = {s["slot_type"]: s for s in stored["slots"]}
    assert by_type["lab"]["period_name"] == "Lab (3 hours)"
    assert by_type["lab"]["start"] == "15:30" and by_type["lab"]["end"] == "18:30"
    assert by_type["break"]["is_break"] is True


async def test_removed_slot_definitions_do_not_reappear(
    session: AsyncSession, monkeypatch
) -> None:
    """ATTENDANCE-009: a save is authoritative; deleted slots stay deleted."""

    def fake_factory():
        class _Ctx:
            async def __aenter__(self):
                return session
            async def __aexit__(self, *args):
                return None
        return lambda: _Ctx()

    monkeypatch.setattr("app.core.database.get_session_factory", fake_factory)
    slots = [
        {"period_number": 1, "period_name": "P1", "start": "09:00", "end": "10:00",
         "is_break": False, "slot_type": "regular", "sort_order": 1},
        {"period_number": 2, "period_name": "P2", "start": "10:00", "end": "11:00",
         "is_break": False, "slot_type": "regular", "sort_order": 2},
        {"period_number": 3, "period_name": "P3", "start": "11:00", "end": "12:00",
         "is_break": False, "slot_type": "regular", "sort_order": 3},
    ]
    await SlotDefinitionService.save_definitions(TENANT, slots)
    await SlotDefinitionService.save_definitions(TENANT, slots[:2])

    stored = await SlotDefinitionService.get_definitions(TENANT)
    numbers = {s["period_number"] for s in stored["slots"]}
    assert numbers == {1, 2}


@pytest.mark.asyncio
async def test_invalid_timetable_times_are_rejected_not_coerced() -> None:
    """ATTENDANCE-010: bad time/day must fail, not silently become 09:00."""
    from app.services.admin.admin_service import AdminService

    with pytest.raises(ValueError, match="INVALID_TIME_FORMAT"):
        await AdminService.create_timetable_slot(
            {
                "section_id": "s1", "course_code": "C1",
                "start_time": "nonsense", "end_time": "10:00",
                "day_of_week": 1,
            }
        )
    with pytest.raises(ValueError, match="END_BEFORE_START"):
        await AdminService.create_timetable_slot(
            {
                "section_id": "s1", "course_code": "C1",
                "start_time": "11:00", "end_time": "10:00",
                "day_of_week": 1,
            }
        )
    with pytest.raises(ValueError, match="INVALID_DAY_OF_WEEK"):
        await AdminService.create_timetable_slot(
            {
                "section_id": "s1", "course_code": "C1",
                "start_time": "09:00", "end_time": "10:00",
                "day_of_week": "funday",
            }
        )


def test_timetable_create_accepts_slot_component_fields() -> None:
    body = TimetableSlotCreate.model_validate({
        "department": "CSE", "section": "A", "room": "R101",
        "subjectName": "Digital Electronics", "subjectCode": "EC2203",
        "startTime": "15:30", "endTime": "18:30", "dayOfWeek": "Tuesday",
        "slotDefinitionId": 9, "slotType": "lab",
        "sectionId": "tenant:2026-27-A", "roomId": "MAIN-R101",
    })
    data = body.model_dump(by_alias=True)
    assert data["slotDefinitionId"] == 9
    assert data["slotType"] == "lab"
    assert data["sectionId"] == "tenant:2026-27-A"
    assert data["roomId"] == "MAIN-R101"


def test_class_levels_are_tenant_owned_ordered_labels() -> None:
    assert SETTINGS_ALLOWED["class_levels"] == "class_levels"
    assert _validate_class_levels(["Class 10", "Inter I", "Inter II", "Class 10"]) == [
        "Class 10", "Inter I", "Inter II"
    ]
    with pytest.raises(InvalidSettingValueError):
        _validate_class_levels(["", "Class 10"])


def test_section_carries_class_level_not_batch_year() -> None:
    body = CreateSectionRequest(
        name="A", class_level="1st Year", academic_year="2026-27", semester="I-Sem",
        program_id="program-1",
    )
    assert body.class_level == "1st Year"
    response = SectionResponse(
        id="s1", name="A", class_level="1st Year",
        academic_year="2026-27", semester="I-Sem",
    )
    assert response.class_level == "1st Year"


async def test_create_slot_passes_slot_identity_through(monkeypatch) -> None:
    captured = {}

    async def fake_create(data):
        captured.update(data)
        return "1"

    async def noop(*args, **kwargs):
        return None

    class _Section:
        program_id = "program-1"
        class_level = "1st Year"
        term_id = "term-1"

    class _FakeSession:
        def __init__(self):
            self.calls = 0

        async def scalar(self, stmt):
            self.calls += 1
            return _Section() if self.calls == 1 else 1

    class _Factory:
        def __init__(self):
            self.session = _FakeSession()

        def __call__(self):
            class _Ctx:
                async def __aenter__(self):
                    return self.session
                async def __aexit__(self, *args):
                    return None
            _Ctx.session = self.session
            return _Ctx()

    monkeypatch.setattr(timetable_service, "get_session_factory", _Factory)
    monkeypatch.setattr("app.services.admin.admin_service.AdminService.create_timetable_slot", fake_create)
    monkeypatch.setattr("app.services.common.cache_invalidator.invalidate_timetable_slot", noop)
    monkeypatch.setattr(timetable_service.TimetableNotificationService, "notify_slot_changed", noop)

    await timetable_service.TimetableService.create_slot({
        "department": "CSE", "section": "A", "room": "R101",
        "subjectCode": "EC2203", "classTeacher": "u-1",
        "startTime": "15:30", "endTime": "18:30", "dayOfWeek": "Tuesday",
        "slotDefinitionId": 9, "slotType": "lab",
        "sectionId": "tenant:2026-27-A", "roomId": "MAIN-R101",
    })
    assert captured["slot_definition_id"] == 9
    assert captured["slot_type"] == "lab"
    assert captured["section_id"] == "tenant:2026-27-A"
    assert captured["room_id"] == "MAIN-R101"
