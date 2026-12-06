"""Schema-completion gates (0047): every scoped model carries institution_id.

These are structural: the column existing is what lets scope_select filter
in phase 2 and RLS enforce in phase 3. Backfill completeness is verified by
scripts/validate_tenant_scope.py against a migrated database.
"""

from pathlib import Path

from app.models.artifact import Artifact, ArtifactUsage
from app.models.attendance_session import AttendanceRecord, AttendanceSummary
from app.models.board_drift_log import BoardDriftLog
from app.models.board_heartbeat import BoardHeartbeat
from app.models.board_profile import BoardProfile
from app.models.board_update_log import BoardUpdateLog
from app.models.department import Device, Program, Section
from app.models.enrollment import Enrollment, TimetableOverride, TimetableSlot
from app.models.faculty_pin import FacultyPin
from app.models.faculty_profile import FacultyProfile
from app.models.media_push import MediaPushSession
from app.models.notification import StoredNotification
from app.models.student_profile import StudentProfile
from app.models.syllabus import (
    CourseOutcome,
    LabExperiment,
    SubjectSyllabus,
    SubjectTextbook,
    SyllabusUnit,
    TopicCompletion,
)
from app.models.transport import BusBoarding, BusDevice, BusPosition, BusTapEvent, BusTrip

SCOPED_MODELS = [
    Artifact,
    ArtifactUsage,
    Program,
    Section,
    Enrollment,
    TimetableSlot,
    TimetableOverride,
    StudentProfile,
    FacultyProfile,
    FacultyPin,
    AttendanceRecord,
    AttendanceSummary,
    BoardProfile,
    BoardHeartbeat,
    BoardDriftLog,
    BoardUpdateLog,
    Device,
    StoredNotification,
    BusDevice,
    BusTrip,
    BusBoarding,
    BusTapEvent,
    BusPosition,
    MediaPushSession,
    SubjectSyllabus,
    SyllabusUnit,
    LabExperiment,
    SubjectTextbook,
    CourseOutcome,
    TopicCompletion,
]


def test_every_scoped_model_has_institution_id():
    for model in SCOPED_MODELS:
        assert hasattr(model, "institution_id"), f"{model.__name__} lacks institution_id"
        col = model.__table__.columns["institution_id"]
        assert col is not None
        fk_targets = [fk.column.table.name for fk in col.foreign_keys]
        assert fk_targets == ["institutions"], (
            f"{model.__tablename__}.institution_id must reference institutions, got {fk_targets}"
        )


def test_scope_select_covers_new_tables():
    from sqlalchemy import select

    from app.core.tenancy.context import TenantContext, set_tenant_context
    from app.core.tenancy.repository import scope_select

    set_tenant_context(TenantContext(tenant_id="mrcet", user_id="u1", role="faculty"))
    try:
        for model in (Section, Enrollment, AttendanceRecord, BusDevice, MediaPushSession):
            stmt = scope_select(select(model), model)
            assert "WHERE" in str(stmt), f"scope_select did not filter {model.__name__}"
    finally:
        from app.core.tenancy.context import clear_tenant_context

        clear_tenant_context()


def test_bootstrap_snapshot_contains_artifact_tables():
    snapshot = (Path(__file__).resolve().parents[2] / "schema" / "bootstrap.sql").read_text()
    assert "CREATE TABLE public.artifacts" in snapshot
    assert "CREATE TABLE public.artifact_usage" in snapshot
    assert "CREATE INDEX ix_resources_board_visible" in snapshot
    assert "board_visible boolean DEFAULT false NOT NULL" in snapshot
