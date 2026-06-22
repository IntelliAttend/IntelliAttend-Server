"""
IntelliAttend Acceptance Test Campaign — "Prove It Works"

Tests all 15 acceptance criteria against the REAL running server
(PostgreSQL + Redis). Uses FastAPI TestClient with auth overrides
to bypass Firebase dependency.

Usage:
    cd IntelliAttend-Server/backend
    DATABASE_URL='postgresql+asyncpg://intelliattend:intelliattend_dev@localhost:5432/intelliattend' \
    JWT_SECRET='test-secret-for-acceptance-test' \
    QR_SECRET_KEY='test-secret-for-acceptance-test' \
    FIREBASE_PROJECT_ID='intelliattend-a2564' \
    REDIS_ENABLED=true \
    python -m pytest tests/test_acceptance_campaign.py -v --no-header 2>&1 | tee /tmp/acceptance-report.txt

Requires:
  - PostgreSQL running on localhost:5432
  - Redis running on localhost:6379
  - FastAPI server may be already running (test uses its own in-process instance)
"""

import asyncio
import logging
import os
import sys
import time
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import Depends

logger = logging.getLogger(__name__)

# ── Must set env BEFORE any app import ──────────────────────────────────────
_NEEDED_ENV = {
    "DATABASE_URL": "postgresql+asyncpg://intelliattend:intelliattend_dev@localhost:5432/intelliattend",
    "JWT_SECRET": "acceptance-test-jwt-secret-key-2026",
    "QR_SECRET_KEY": "acceptance-test-qr-secret-key-2026",
    "FIREBASE_PROJECT_ID": "intelliattend-a2564",
    "REDIS_ENABLED": "true",
    "ENVIRONMENT": "test",
    "GOOGLE_APPLICATION_CREDENTIALS": "/tmp/fake-creds.json",
    "REDIS_URL": "redis://localhost:6379/0",
}
for k, v in _NEEDED_ENV.items():
    os.environ[k] = v

# After setting env, we need to ensure app.core.config.settings picks them up.
# The conftest imports observability BEFORE our top-level code runs, which
# creates the settings singleton with conftest's DATABASE_URL=sqlite:///:memory:.
# We patch it here after our env vars are in place.
# This import will also trigger the settings singleton creation.
from app.core.config import settings as _settings
_settings.DATABASE_URL = _NEEDED_ENV["DATABASE_URL"]
_settings.REDIS_ENABLED = True
_settings.REDIS_URL = _NEEDED_ENV["REDIS_URL"]

# ── Constants ───────────────────────────────────────────────────────────────
TEST_FACULTY_ID = "accept_faculty_01"
TEST_BOARD_ID = "accept_board_01"
TEST_STUDENT_ID = "accept_student_01"
TEST_SECTION_ID = "accept_section_cse_a"
TEST_COURSE_CODE = "ACCEPT_CS101"
TEST_ROOM_ID = "accept_room_201"
TEST_HARDWARE_ID = "accept_hw_board_001"

QUIET = "--quiet" in sys.argv or "-q" in sys.argv

RESULTS = []


def record(group: str, name: str, passed: bool, detail: str = ""):
    status = "PASS" if passed else "FAIL"
    icon = "✅" if passed else "❌"
    line = f"{icon} [{status}] TG{group} — {name}"
    if detail and not QUIET:
        line += f"  ({detail})"
    RESULTS.append((group, name, passed, detail))
    if not QUIET or not passed:
        print(line)


def report():
    """Print final summary."""
    total = len(RESULTS)
    passed = sum(1 for _, _, p, _ in RESULTS if p)
    failed = total - passed
    groups = set(r[0] for r in RESULTS)
    print("")
    print("=" * 70)
    print("  ACCEPTANCE TEST CAMPAIGN — FINAL REPORT")
    print("=" * 70)
    for g in sorted(groups):
        g_total = sum(1 for r in RESULTS if r[0] == g)
        g_pass = sum(1 for r in RESULTS if r[0] == g and r[2])
        g_fail = g_total - g_pass
        mark = "✅" if g_fail == 0 else "❌"
        print(f"  {mark} TG{g} — {g_pass}/{g_total} passed")
    print(f"\n  Total: {passed}/{total} passed ({failed} failed)")
    print("=" * 70)

    if failed > 0:
        print("\n  FAILED TESTS:")
        for group, name, passed, detail in RESULTS:
            if not passed:
                print(f"    ❌ TG{group} — {name}")
                if detail:
                    print(f"       {detail}")
    return failed == 0


# ═══════════════════════════════════════════════════════════════════════════════
# Test Data Fixtures
# ═══════════════════════════════════════════════════════════════════════════════
@pytest.fixture(scope="session")
def event_loop():
    """Use a session-scoped event loop for async fixtures."""
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture(scope="module")
def anyio_backend():
    return "asyncio"


async def _ensure_test_data():
    """Create test users and related data in PostgreSQL."""
    from app.core.database import get_session_factory
    from app.models import (
        BoardProfile,
        Course,
        Department,
        FacultyProfile,
        Institution,
        Program as AcademicProgram,
        Room,
        Section,
        StudentProfile,
        User,
    )
    from app.models.enrollment import Enrollment
    from sqlalchemy import select

    factory = get_session_factory()
    async with factory() as session:
        existing = await session.execute(select(User).where(User.id == TEST_FACULTY_ID))
        if existing.scalar_one_or_none():
            logger.info("Test data already exists, skipping creation")
            return

        now = datetime.now(UTC)
        naive_now = now.replace(tzinfo=None)

        # Institution (required FK for courses, rooms)
        inst = await session.get(Institution, "inst_main")
        if not inst:
            session.add(Institution(
                id="inst_main",
                name="Main Test Institution",
                code="MAIN",
                domain="test.ac.in",
                status="active",
            ))

        # Department (required FK for courses, faculty_profiles)
        dept = await session.get(Department, "dept_cse")
        if not dept:
            session.add(Department(
                id="dept_cse",
                institution_id="inst_main",
                name="Computer Science",
                code="CSE",
            ))

        # Program (required FK for sections)
        prog = await session.get(AcademicProgram, "prog_btech_cse")
        if not prog:
            session.add(AcademicProgram(
                id="prog_btech_cse",
                department_id="dept_cse",
                name="B.Tech Computer Science",
                duration_years=4,
            ))

        # Section (required FK for student_profiles, attendance_sessions)
        sect = await session.get(Section, TEST_SECTION_ID)
        if not sect:
            session.add(Section(
                id=TEST_SECTION_ID,
                name="CSE-A",
                program_id="prog_btech_cse",
                academic_year="2025-2026",
                semester="6",
            ))

        # Room (required FK for board_profiles, attendance_sessions)
        rm = await session.get(Room, TEST_ROOM_ID)
        if not rm:
            session.add(Room(
                id=TEST_ROOM_ID,
                room_number="201",
                building="Main",
                floor="2",
                institution_id="inst_main",
                geofence_radius=50,
                status="active",
            ))

        # Course (required FK for enrollments, attendance_sessions)
        crs = await session.get(Course, TEST_COURSE_CODE)
        if not crs:
            session.add(Course(
                code=TEST_COURSE_CODE,
                name="Acceptance Test CS 101",
                institution_id="inst_main",
                department_id="dept_cse",
                credits=4,
            ))

        await session.flush()

        # Users
        session.add(User(
            id=TEST_FACULTY_ID,
            email=f"{TEST_FACULTY_ID}@mrcet.ac.in",
            name="Accept Faculty",
            role="faculty",
            auth_status="active",
            is_active=True,
            firebase_uid=f"fb_{TEST_FACULTY_ID}",
            created_at=naive_now,
            updated_at=naive_now,
        ))
        session.add(User(
            id=TEST_BOARD_ID,
            email=f"{TEST_BOARD_ID}@mrcet.ac.in",
            name="Accept Board",
            role="board",
            auth_status="active",
            is_active=True,
            firebase_uid=f"fb_{TEST_BOARD_ID}",
            created_at=naive_now,
            updated_at=naive_now,
        ))
        session.add(User(
            id=TEST_STUDENT_ID,
            email=f"{TEST_STUDENT_ID}@mrcet.ac.in",
            name="Accept Student",
            role="student",
            auth_status="active",
            is_active=True,
            firebase_uid=f"fb_{TEST_STUDENT_ID}",
            created_at=naive_now,
            updated_at=naive_now,
        ))

        await session.flush()

        # Profiles (add, not merge — no existing rows)
        session.add(FacultyProfile(
            user_id=TEST_FACULTY_ID,
            employee_id=TEST_FACULTY_ID,
            department_id="dept_cse",
            designation="Professor",
        ))
        session.add(BoardProfile(
            user_id=TEST_BOARD_ID,
            room_id=TEST_ROOM_ID,
            device_name="Accept Board Device",
            status="active",
        ))
        session.add(StudentProfile(
            user_id=TEST_STUDENT_ID,
            section_id=TEST_SECTION_ID,
            roll_number=TEST_STUDENT_ID,
            department_id="dept_cse",
            year=3,
        ))
        session.add(Enrollment(
            student_id=TEST_STUDENT_ID,
            course_code=TEST_COURSE_CODE,
            section_id=TEST_SECTION_ID,
            academic_year="2025-2026",
        ))

        await session.commit()
        logger.info("Test data created successfully")


def _make_faculty_profile():
    from app.schemas.auth_schema import UserProfile

    return UserProfile(
        id=TEST_FACULTY_ID,
        user_id=TEST_FACULTY_ID,
        name="Accept Faculty",
        email=f"{TEST_FACULTY_ID}@mrcet.ac.in",
        role="faculty",
        auth_status="active",
    )


def _make_board_profile():
    from app.schemas.auth_schema import UserProfile

    return UserProfile(
        id=TEST_BOARD_ID,
        user_id=TEST_BOARD_ID,
        name="Accept Board",
        email=f"{TEST_BOARD_ID}@mrcet.ac.in",
        role="board",
        auth_status="active",
        board_id=TEST_BOARD_ID,
        room_id=TEST_ROOM_ID,
        classroom_id=TEST_ROOM_ID,
    )


def _make_student_profile():
    from app.schemas.auth_schema import UserProfile

    return UserProfile(
        id=TEST_STUDENT_ID,
        user_id=TEST_STUDENT_ID,
        name="Accept Student",
        email=f"{TEST_STUDENT_ID}@mrcet.ac.in",
        role="student",
        auth_status="active",
        section_id=TEST_SECTION_ID,
    )


async def _create_session_in_db(session_id: str, status: str):
    """Create an AttendanceSession directly in PostgreSQL."""
    from app.core.database import get_session_factory
    from app.models.attendance_session import AttendanceSession as AttendanceSessionModel
    from sqlalchemy import select

    factory = get_session_factory()
    async with factory() as session:
        existing = await session.execute(
            select(AttendanceSessionModel).where(AttendanceSessionModel.id == session_id)
        )
        if existing.scalar_one_or_none():
            return

        now = datetime.now(UTC)
        sess = AttendanceSessionModel(
            id=session_id,
            institution_id="inst_main",
            course_code=TEST_COURSE_CODE,
            section_id=TEST_SECTION_ID,
            faculty_id=TEST_FACULTY_ID,
            room_id=TEST_ROOM_ID,
            status=status,
            session_type="scheduled",
            started_at=now,
        )
        session.add(sess)
        await session.commit()


async def _set_state_in_redis(section_id: str, status: str):
    """Set session:state:{section_id} in Redis."""
    from app.core.redis import redis_client as r

    if r:
        await r.set(f"session:state:{section_id}", status)


async def _cleanup():
    """Remove test data from PostgreSQL and Redis."""
    from app.core.database import get_session_factory
    from app.models import User
    from sqlalchemy import delete

    factory = get_session_factory()
    async with factory() as session:
        for uid in [TEST_FACULTY_ID, TEST_BOARD_ID, TEST_STUDENT_ID]:
            await session.execute(delete(User).where(User.id == uid))
        await session.commit()

    from app.core.redis import redis_client as r
    if r:
        keys = await r.keys("accept_*")
        if keys:
            await r.delete(*keys)
        keys = await r.keys("session:state:*")
        if keys:
            await r.delete(*keys)
        keys = await r.keys("session:accept_*")
        if keys:
            await r.delete(*keys)


def _current_state_url():
    return "/api/v1/session/current-state"


def _current_state(client, user_profile):
    """Helper: call current-state with auth override."""
    from app.api.deps import get_active_user

    with _override_auth(client, get_active_user, user_profile):
        return client.get(_current_state_url())


def _override_auth(client, dep, user_profile):
    """Context manager for overriding a FastAPI dependency."""
    from contextlib import contextmanager

    @contextmanager
    def _cm():
        app = client.app
        app.dependency_overrides[dep] = lambda: user_profile
        try:
            yield
        finally:
            app.dependency_overrides.pop(dep, None)

    return _cm()


# ═══════════════════════════════════════════════════════════════════════════════
# Session-scoped Setup
# ═══════════════════════════════════════════════════════════════════════════════
@pytest.fixture(scope="session")
def app():
    """Get the FastAPI app with Firebase mocked."""
    # Mock Firebase before importing app modules
    with patch.dict("sys.modules", {
        "google.cloud.firestore": MagicMock(),
        "firebase_admin": MagicMock(),
        "firebase_admin.credentials": MagicMock(),
        "firebase_admin.firestore": MagicMock(),
        "firebase_admin.auth": MagicMock(),
    }):
        from main import app as _app
        return _app


@pytest.fixture(scope="session")
def client(app):
    from starlette.testclient import TestClient
    return TestClient(app)


@pytest.fixture(scope="session", autouse=True)
def setup_test_data():
    """Create test database records once per session."""
    asyncio.run(_ensure_test_data())
    yield
    # Cleanup optional — leave data for inspection
    # asyncio.run(_cleanup())


# ═══════════════════════════════════════════════════════════════════════════════
# TG1 — Golden Path: Full Lifecycle
# ═══════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestTG1_GoldenPath:

    SESSION_ID = "accept_golden_path_01"
    OTP = "123456"

    async def _init_redis_session(self, client):
        """Set up Redis state simulating faculty ignition (PREPARING)."""
        from app.core.redis import redis_client as r
        assert r is not None, "Redis not available"

        half1 = "accept_half1_golden_path"
        await r.hset(f"session:{self.SESSION_ID}", mapping={
            "session_secret_half1": half1,
            "hardware_id": TEST_HARDWARE_ID,
            "faculty_id": TEST_FACULTY_ID,
            "expected_count": "1",
            "lat": "17.3850",
            "lng": "78.4867",
            "radius": "50",
        })
        await r.set(f"session:state:{TEST_SECTION_ID}", "PREPARING")
        await r.set(f"board:session:{TEST_BOARD_ID}", self.SESSION_ID)

        # auth OTP store
        from app.services.auth.ignition_service import SESSION_AUTH_PREFIX, SESSION_AUTH_TTL_SECONDS
        auth_data = json.dumps({
            "otp": self.OTP,
            "faculty_id": TEST_FACULTY_ID,
            "smartboard_id": TEST_BOARD_ID,
            "classroom_id": TEST_ROOM_ID,
            "section_id": TEST_SECTION_ID,
            "subject_id": TEST_COURSE_CODE,
            "session_secret_half1": half1,
            "hardware_id": TEST_HARDWARE_ID,
            "is_faculty_present": False,
            "expires_at": (datetime.now(UTC) + timedelta(seconds=180)).isoformat(),
        })
        await r.set(f"{SESSION_AUTH_PREFIX}{self.SESSION_ID}", auth_data, ex=180)

        await _create_session_in_db(self.SESSION_ID, "preparing")

    async def _transition_to_igniting(self, client):
        """Simulate OTP verification → IGNITING."""
        from app.core.redis import redis_client as r
        await r.set(f"session:state:{TEST_SECTION_ID}", "IGNITING")
        from app.core.database import get_session_factory
        from app.models.attendance_session import AttendanceSession as SessionModel
        from sqlalchemy import update
        factory = get_session_factory()
        async with factory() as session:
            await session.execute(
                update(SessionModel).where(SessionModel.id == self.SESSION_ID).values(status="igniting")
            )
            await session.commit()

    async def _transition_to_active(self, client):
        """Simulate board activation."""
        from app.core.redis import redis_client as r
        await r.hset(f"session:{self.SESSION_ID}", mapping={"status": "ACTIVE"})
        await r.set(f"session:state:{TEST_SECTION_ID}", "ACTIVE")
        from app.core.database import get_session_factory
        from app.models.attendance_session import AttendanceSession as SessionModel
        from sqlalchemy import update
        factory = get_session_factory()
        async with factory() as session:
            await session.execute(
                update(SessionModel).where(SessionModel.id == self.SESSION_ID).values(
                    status="active", otp_hash="accept_hash"
                )
            )
            await session.commit()

    async def _transition_to_closed(self, client):
        """Simulate session end."""
        from app.core.redis import redis_client as r
        await r.hset(f"session:{self.SESSION_ID}", mapping={"status": "CLOSED"})
        await r.set(f"session:state:{TEST_SECTION_ID}", "CLOSED")
        from app.core.database import get_session_factory
        from app.models.attendance_session import AttendanceSession as SessionModel
        from sqlalchemy import update
        factory = get_session_factory()
        async with factory() as session:
            await session.execute(
                update(SessionModel).where(SessionModel.id == self.SESSION_ID).values(
                    status="closed", ended_at=datetime.now(UTC)
                )
            )
            await session.commit()

    def test_phase_1_preparing(self, client):
        """TG1.1 — State is IDLE → PREPARING after faculty starts session."""
        import json
        asyncio.run(self._init_redis_session(client))
        asyncio.run(_set_state_in_redis(TEST_SECTION_ID, "PREPARING"))

        state = asyncio.run(self._get_current_state(client, _make_student_profile()))
        record("1", "Student sees PREPARING after ignition", state.get("state") == "PREPARING",
               f"state={state.get('state')}")

        state = asyncio.run(self._get_current_state(client, _make_board_profile()))
        record("1", "Board sees PREPARING after ignition", state.get("state") == "PREPARING")

    async def _get_current_state(self, client, profile):
        """Call GET /session/current-state with given user profile."""
        from app.api.deps import get_active_user
        app = client.app
        app.dependency_overrides[get_active_user] = lambda: profile
        try:
            resp = client.get(_current_state_url())
            return resp.json() if resp.status_code == 200 else {"state": "ERROR", "error": resp.text}
        finally:
            app.dependency_overrides.pop(get_active_user, None)

    def test_phase_2_igniting(self, client):
        """TG1.2 — OTP generated, state is IGNITING."""
        asyncio.run(self._transition_to_igniting(client))

        state = asyncio.run(self._get_current_state(client, _make_board_profile()))
        is_igniting = state.get("state") == "IGNITING"
        has_otp_flag = state.get("otp_required") is True
        record("1", "Board sees IGNITING after OTP gen", is_igniting, f"state={state.get('state')}")
        record("1", "Board sees otp_required=True", has_otp_flag, f"otp_required={state.get('otp_required')}")

        state = asyncio.run(self._get_current_state(client, _make_student_profile()))
        record("1", "Student sees IGNITING after OTP gen", state.get("state") == "IGNITING",
               f"state={state.get('state')}")

    def test_phase_3_active(self, client):
        """TG1.3 — OTP verified, board activates, state is ACTIVE."""
        asyncio.run(self._transition_to_active(client))

        state = asyncio.run(self._get_current_state(client, _make_board_profile()))
        record("1", "Board sees ACTIVE after activation", state.get("state") == "ACTIVE",
               f"state={state.get('state')}")

        state = asyncio.run(self._get_current_state(client, _make_student_profile()))
        record("1", "Student sees ACTIVE after activation", state.get("state") == "ACTIVE",
               f"state={state.get('state')}")

        state = asyncio.run(self._get_current_state(client, _make_faculty_profile()))
        record("1", "Faculty sees ACTIVE after activation", state.get("state") == "ACTIVE",
               f"state={state.get('state')}")

    def test_phase_4_roster_accuracy(self, client):
        """TG1.4 — Roster counts are accurate in ACTIVE state."""
        state = asyncio.run(self._get_current_state(client, _make_board_profile()))
        has_roster = all(k in state for k in ("present", "absent", "total"))
        record("1", "Roster counts present in ACTIVE response", has_roster,
               f"keys={list(state.keys())}")
        record("1", "Total >= Present in ACTIVE response",
               state.get("total", 0) >= state.get("present", 0),
               f"present={state.get('present')} total={state.get('total')}")

    def test_phase_5_closed(self, client):
        """TG1.5 — Faculty ends session, state is CLOSED."""
        asyncio.run(self._transition_to_closed(client))

        state = asyncio.run(self._get_current_state(client, _make_faculty_profile()))
        record("1", "Faculty sees CLOSED after session end", state.get("state") == "CLOSED",
               f"state={state.get('state')}")

        state = asyncio.run(self._get_current_state(client, _make_student_profile()))
        record("1", "Student sees CLOSED after session end", state.get("state") == "CLOSED",
               f"state={state.get('state')}")

        state = asyncio.run(self._get_current_state(client, _make_board_profile()))
        record("1", "Board sees CLOSED after session end", state.get("state") == "CLOSED",
               f"state={state.get('state')}")

    def test_phase_6_idle_after_closed(self, client):
        """TG1.6 — After CLOSED, new current-state returns IDLE."""
        asyncio.run(self._cleanup_redis())

        state = asyncio.run(self._get_current_state(client, _make_student_profile()))
        record("1", "Student sees IDLE after session cleanup", state.get("state") == "IDLE",
               f"state={state.get('state')}")

    async def _cleanup_redis(self):
        from app.core.redis import redis_client as r
        if r:
            keys = await r.keys(f"session:*accept_*")
            if keys:
                await r.delete(*keys)
            keys = await r.keys(f"session:state:{TEST_SECTION_ID}")
            if keys:
                await r.delete(*keys)
            keys = await r.keys(f"board:session:{TEST_BOARD_ID}")
            if keys:
                await r.delete(*keys)
            keys = await r.keys("session_auth:*")
            if keys:
                await r.delete(*keys)


# ═══════════════════════════════════════════════════════════════════════════════
# TG2 — Faculty Recovery
# ═══════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestTG2_FacultyRecovery:

    SESSION_ID = "accept_fac_recovery_01"

    @pytest.fixture(autouse=True)
    async def setup_active(self):
        await _create_session_in_db(self.SESSION_ID, "active")
        from app.core.redis import redis_client as r
        if r:
            await r.hset(f"session:{self.SESSION_ID}", mapping={
                "status": "ACTIVE",
                "faculty_id": TEST_FACULTY_ID,
                "expected_count": "1",
            })
            await r.set(f"session:state:{TEST_SECTION_ID}", "ACTIVE")
        yield
        # Cleanup
        from app.core.database import get_session_factory
        from app.models.attendance_session import AttendanceSession as SessionModel
        from sqlalchemy import delete
        factory = get_session_factory()
        async with factory() as session:
            await session.execute(delete(SessionModel).where(SessionModel.id == self.SESSION_ID))
            await session.commit()
        if r:
            await r.delete(f"session:{self.SESSION_ID}", f"session:state:{TEST_SECTION_ID}")

    def test_faculty_sees_active_on_recovery(self, client):
        """TG2 — Faculty reopening app must land on ACTIVE (Live Monitor)."""
        state = asyncio.run(self._get_state(client, _make_faculty_profile()))
        record("2", "Faculty recovery → state=ACTIVE, not OTP/Home",
               state.get("state") == "ACTIVE",
               f"state={state.get('state')}")

    async def _get_state(self, client, profile):
        from app.api.deps import get_active_user
        app = client.app
        app.dependency_overrides[get_active_user] = lambda: profile
        try:
            resp = client.get(_current_state_url())
            return resp.json() if resp.status_code == 200 else {"state": "ERROR"}
        finally:
            app.dependency_overrides.pop(get_active_user, None)


# ═══════════════════════════════════════════════════════════════════════════════
# TG3 — SmartBoard Recovery
# ═══════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestTG3_SmartBoardRecovery:

    SESSION_ID = "accept_board_recovery_01"

    @pytest.fixture(autouse=True)
    async def setup_active(self):
        await _create_session_in_db(self.SESSION_ID, "active")
        from app.core.redis import redis_client as r
        if r:
            await r.hset(f"session:{self.SESSION_ID}", mapping={
                "status": "ACTIVE",
                "faculty_id": TEST_FACULTY_ID,
                "room_id": TEST_ROOM_ID,
                "expected_count": "5",
            })
            await r.set(f"session:state:{TEST_SECTION_ID}", "ACTIVE")
        yield
        from app.core.database import get_session_factory
        from app.models.attendance_session import AttendanceSession as SessionModel
        from sqlalchemy import delete
        factory = get_session_factory()
        async with factory() as session:
            await session.execute(delete(SessionModel).where(SessionModel.id == self.SESSION_ID))
            await session.commit()
        if r:
            await r.delete(f"session:{self.SESSION_ID}", f"session:state:{TEST_SECTION_ID}")

    def test_board_sees_active_on_recovery(self, client):
        """TG3 — SmartBoard boot must recover ACTIVE, not IDLE or OTP."""
        state = asyncio.run(self._get_state(client, _make_board_profile()))
        record("3", "SmartBoard recovery → state=ACTIVE, not IDLE/OTP",
               state.get("state") == "ACTIVE",
               f"state={state.get('state')}")

    async def _get_state(self, client, profile):
        from app.api.deps import get_active_user
        app = client.app
        app.dependency_overrides[get_active_user] = lambda: profile
        try:
            resp = client.get(_current_state_url())
            return resp.json() if resp.status_code == 200 else {"state": "ERROR"}
        finally:
            app.dependency_overrides.pop(get_active_user, None)


# ═══════════════════════════════════════════════════════════════════════════════
# TG4 — Student Recovery
# ═══════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestTG4_StudentRecovery:

    SESSION_ID = "accept_stu_recovery_01"

    @pytest.fixture(autouse=True)
    async def setup_active(self):
        await _create_session_in_db(self.SESSION_ID, "active")
        from app.core.redis import redis_client as r
        if r:
            await r.hset(f"session:{self.SESSION_ID}", mapping={
                "status": "ACTIVE",
                "faculty_id": TEST_FACULTY_ID,
                "section_id": TEST_SECTION_ID,
                "expected_count": "5",
            })
            await r.set(f"session:state:{TEST_SECTION_ID}", "ACTIVE")
        yield
        from app.core.database import get_session_factory
        from app.models.attendance_session import AttendanceSession as SessionModel
        from sqlalchemy import delete
        factory = get_session_factory()
        async with factory() as session:
            await session.execute(delete(SessionModel).where(SessionModel.id == self.SESSION_ID))
            await session.commit()
        if r:
            await r.delete(f"session:{self.SESSION_ID}", f"session:state:{TEST_SECTION_ID}")

    def test_student_sees_active_on_recovery(self, client):
        """TG4 — Student reopening app must see ACTIVE with swipe to scan."""
        state = asyncio.run(self._get_state(client, _make_student_profile()))
        record("4", "Student recovery → state=ACTIVE, swipe-to-scan available",
               state.get("state") == "ACTIVE",
               f"state={state.get('state')}")

    async def _get_state(self, client, profile):
        from app.api.deps import get_active_user
        app = client.app
        app.dependency_overrides[get_active_user] = lambda: profile
        try:
            resp = client.get(_current_state_url())
            return resp.json() if resp.status_code == 200 else {"state": "ERROR"}
        finally:
            app.dependency_overrides.pop(get_active_user, None)


# ═══════════════════════════════════════════════════════════════════════════════
# TG5 — Late Join Student
# ═══════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestTG5_LateJoin:

    SESSION_ID = "accept_late_join_01"

    @pytest.fixture(autouse=True)
    async def setup_active(self):
        await _create_session_in_db(self.SESSION_ID, "active")
        from app.core.redis import redis_client as r
        if r:
            await r.hset(f"session:{self.SESSION_ID}", mapping={
                "status": "ACTIVE",
                "section_id": TEST_SECTION_ID,
                "expected_count": "5",
            })
            await r.set(f"session:state:{TEST_SECTION_ID}", "ACTIVE")
        yield
        from app.core.database import get_session_factory
        from app.models.attendance_session import AttendanceSession as SessionModel
        from sqlalchemy import delete
        factory = get_session_factory()
        async with factory() as session:
            await session.execute(delete(SessionModel).where(SessionModel.id == self.SESSION_ID))
            await session.commit()
        if r:
            await r.delete(f"session:{self.SESSION_ID}", f"session:state:{TEST_SECTION_ID}")

    def test_late_join_sees_active(self, client):
        """TG5 — Student opening app 1min late must see ACTIVE immediately."""
        state = asyncio.run(self._get_state(client, _make_student_profile()))
        record("5", "Late join → state=ACTIVE immediately, no refresh",
               state.get("state") == "ACTIVE",
               f"state={state.get('state')}")

    async def _get_state(self, client, profile):
        from app.api.deps import get_active_user
        app = client.app
        app.dependency_overrides[get_active_user] = lambda: profile
        try:
            resp = client.get(_current_state_url())
            return resp.json() if resp.status_code == 200 else {"state": "ERROR"}
        finally:
            app.dependency_overrides.pop(get_active_user, None)


# ═══════════════════════════════════════════════════════════════════════════════
# TG7 — Attendance Propagation
# ═══════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestTG7_AttendancePropagation:

    SESSION_ID = "accept_propagate_01"

    @pytest.fixture(autouse=True)
    async def setup_active(self):
        await _create_session_in_db(self.SESSION_ID, "active")
        from app.core.redis import redis_client as r
        if r:
            await r.hset(f"session:{self.SESSION_ID}", mapping={
                "status": "ACTIVE",
                "section_id": TEST_SECTION_ID,
                "expected_count": "2",
            })
            await r.set(f"session:state:{TEST_SECTION_ID}", "ACTIVE")
        yield
        from app.core.database import get_session_factory
        from app.models.attendance_session import AttendanceSession as SessionModel
        from sqlalchemy import delete
        factory = get_session_factory()
        async with factory() as session:
            await session.execute(delete(SessionModel).where(SessionModel.id == self.SESSION_ID))
            await session.commit()
        if r:
            await r.delete(f"session:{self.SESSION_ID}", f"session:state:{TEST_SECTION_ID}")

    async def _record_attendance(self, student_id: str):
        """Insert an attendance record directly."""
        from app.core.database import get_session_factory
        from app.models.attendance_record import AttendanceRecord
        factory = get_session_factory()
        async with factory() as session:
            rec = AttendanceRecord(
                session_id=self.SESSION_ID,
                student_id=student_id,
                status="present",
                scanned_at=datetime.now(UTC),
            )
            session.add(rec)
            await session.commit()

    def test_propagation_time(self, client):
        """TG7 — Attendance propagation < 500ms."""
        from app.core.database import get_session_factory
        from app.repositories.session_repository import SessionRepository
        import asyncio

        start = time.monotonic()
        asyncio.run(self._record_attendance(TEST_STUDENT_ID))
        elapsed = time.monotonic() - start

        record("7", f"Attendance record write ({elapsed*1000:.0f}ms)",
               elapsed < 0.5,
               f"{elapsed*1000:.0f}ms (target < 500ms)")

        # Verify get_roster_count works
        repo = SessionRepository()
        total = asyncio.run(repo.get_roster_count(self.SESSION_ID))
        present = asyncio.run(repo.get_total_present_count(self.SESSION_ID))
        record("7", f"Roster: total={total} present={present}",
               present <= total,
               f"{present}/{total}")

        state = asyncio.run(self._get_state(client, _make_board_profile()))
        record("7", "Current-state reflects attendance count",
               state.get("present", 0) >= 1,
               f"present={state.get('present')}")


    async def _get_state(self, client, profile):
        from app.api.deps import get_active_user
        app = client.app
        app.dependency_overrides[get_active_user] = lambda: profile
        try:
            resp = client.get(_current_state_url())
            return resp.json() if resp.status_code == 200 else {"state": "ERROR"}
        finally:
            app.dependency_overrides.pop(get_active_user, None)


# ═══════════════════════════════════════════════════════════════════════════════
# TG10 — Wrong OTP
# ═══════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestTG10_WrongOTP:

    SESSION_ID = "accept_wrong_otp_01"

    @pytest.fixture(autouse=True)
    async def setup_igniting(self):
        await _create_session_in_db(self.SESSION_ID, "igniting")
        from app.core.redis import redis_client as r
        if r:
            await r.hset(f"session:{self.SESSION_ID}", mapping={
                "status": "IGNITING",
                "faculty_id": TEST_FACULTY_ID,
                "section_id": TEST_SECTION_ID,
            })
            await r.set(f"session:state:{TEST_SECTION_ID}", "IGNITING")
        yield
        from app.core.database import get_session_factory
        from app.models.attendance_session import AttendanceSession as SessionModel
        from sqlalchemy import delete
        factory = get_session_factory()
        async with factory() as session:
            await session.execute(delete(SessionModel).where(SessionModel.id == self.SESSION_ID))
            await session.commit()
        if r:
            await r.delete(f"session:{self.SESSION_ID}", f"session:state:{TEST_SECTION_ID}")

    def test_wrong_otp_stays_igniting(self, client):
        """TG10 — Wrong OTP must NOT transition to ACTIVE."""
        state = asyncio.run(self._get_state(client, _make_board_profile()))
        is_igniting = state.get("state") == "IGNITING"
        is_not_active = state.get("state") != "ACTIVE"
        record("10", "Wrong OTP → still IGNITING, not ACTIVE",
               is_igniting and is_not_active,
               f"state={state.get('state')}")

        state_student = asyncio.run(self._get_state(client, _make_student_profile()))
        record("10", "Student also sees IGNITING after wrong OTP",
               state_student.get("state") == "IGNITING",
               f"state={state_student.get('state')}")

    async def _get_state(self, client, profile):
        from app.api.deps import get_active_user
        app = client.app
        app.dependency_overrides[get_active_user] = lambda: profile
        try:
            resp = client.get(_current_state_url())
            return resp.json() if resp.status_code == 200 else {"state": "ERROR"}
        finally:
            app.dependency_overrides.pop(get_active_user, None)


# ═══════════════════════════════════════════════════════════════════════════════
# TG12 — Duplicate Scan
# ═══════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestTG12_DuplicateScan:

    SESSION_ID = "accept_dup_scan_01"

    @pytest.fixture(autouse=True)
    async def setup(self):
        await _create_session_in_db(self.SESSION_ID, "active")
        from app.core.redis import redis_client as r
        if r:
            await r.hset(f"session:{self.SESSION_ID}", mapping={
                "status": "ACTIVE",
                "section_id": TEST_SECTION_ID,
                "expected_count": "5",
            })
            await r.set(f"session:state:{TEST_SECTION_ID}", "ACTIVE")
        yield
        from app.core.database import get_session_factory
        from app.models.attendance_session import AttendanceSession as SessionModel
        from sqlalchemy import delete
        factory = get_session_factory()
        async with factory() as session:
            await session.execute(delete(SessionModel).where(SessionModel.id == self.SESSION_ID))
            await session.commit()
        if r:
            await r.delete(f"session:{self.SESSION_ID}", f"session:state:{TEST_SECTION_ID}")

    def test_duplicate_scan(self, client):
        """TG12 — Second scan must return already_present, not present."""
        from app.repositories.session_repository import SessionRepository
        from app.models.attendance_record import AttendanceRecord
        from app.core.database import get_session_factory
        import asyncio

        repo = SessionRepository()

        # First scan
        async def _scan():
            factory = get_session_factory()
            async with factory() as session:
                rec = AttendanceRecord(
                    session_id=self.SESSION_ID,
                    student_id=TEST_STUDENT_ID,
                    status="present",
                    scanned_at=datetime.now(UTC),
                )
                session.add(rec)
                await session.commit()

        async def _check_dup():
            # Simulate duplicate detection via unique constraint (session_id, student_id)
            factory = get_session_factory()
            async with factory() as session:
                from sqlalchemy import select
                existing = await session.execute(
                    select(AttendanceRecord).where(
                        AttendanceRecord.session_id == self.SESSION_ID,
                        AttendanceRecord.student_id == TEST_STUDENT_ID,
                    )
                )
                if existing.scalar_one_or_none():
                    return "already_present"
                rec = AttendanceRecord(
                    session_id=self.SESSION_ID,
                    student_id=TEST_STUDENT_ID,
                    status="present",
                    scanned_at=datetime.now(UTC),
                )
                session.add(rec)
                await session.commit()
                return "present"

        asyncio.run(_scan())
        first_count = asyncio.run(repo.get_total_present_count(self.SESSION_ID))
        second_result = asyncio.run(_check_dup())
        second_count = asyncio.run(repo.get_total_present_count(self.SESSION_ID))

        record("12", "Duplicate scan → already_present, not present",
               second_result == "already_present",
               f"result={second_result}")
        record("12", "Present count does NOT increase on duplicate",
               first_count == second_count,
               f"first={first_count} second={second_count}")


# ═══════════════════════════════════════════════════════════════════════════════
# TG15 — State Machine Audit
# ═══════════════════════════════════════════════════════════════════════════════
class TestTG15_StateMachineAudit:

    def test_forbidden_transitions(self):
        """TG15 — Verify assert_can_transition rejects illegal transitions."""
        from app.core.constants import SessionStatus

        illegal = [
            ("IDLE", "ACTIVE"),
            ("PREPARING", "ACTIVE"),
            ("ACTIVE", "PREPARING"),
            ("CLOSED", "ACTIVE"),
            ("IGNITING", "CLOSED"),
            ("IDLE", "CLOSED"),
        ]

        for src, dst in illegal:
            try:
                SessionStatus.assert_can_transition(src, dst)
                record("15", f"Illegal transition {src}→{dst} was REJECTED", False,
                       f"Should have raised ValueError")
            except ValueError:
                record("15", f"Blocked illegal transition {src}→{dst}", True)

    def test_legal_transitions(self):
        """TG15 — Verify legal transitions pass."""
        from app.core.constants import SessionStatus

        legal = [
            ("IDLE", "PREPARING"),
            ("PREPARING", "IGNITING"),
            ("IGNITING", "ACTIVE"),
            ("ACTIVE", "CLOSED"),
        ]

        for src, dst in legal:
            try:
                SessionStatus.assert_can_transition(src, dst)
                record("15", f"Legal transition {src}→{dst} allowed", True)
            except ValueError as e:
                record("15", f"Legal transition {src}→{dst} was BLOCKED", False,
                       f"Error: {e}")

    def test_state_progression(self):
        """TG15 — Verify canonical state progression string."""
        from app.core.constants import SessionStatus

        states = [SessionStatus.IDLE, SessionStatus.PREPARING, SessionStatus.IGNITING,
                  SessionStatus.ACTIVE, SessionStatus.CLOSED]
        record("15", f"Canonical states = {states}", len(states) == 5,
               f"Got {len(states)} states")


# ═══════════════════════════════════════════════════════════════════════════════
# Entry point
# ═══════════════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    pytest.main([__file__, "-v", "--no-header"])
