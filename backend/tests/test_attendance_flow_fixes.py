"""
End-to-end tests for the attendance flow fixes.

Tests all critical paths that were broken and are now fixed:
  1. AnomalyDetectionService stub — no crash on record_attendance
  2. attendance/attendance_service.py record_attendance → PostgreSQL
  3. faculty_manual_service mark_manual + mark_correction → PostgreSQL
  4. session.py sync_offline_vault — no NameError
  5. BoardAttendanceWorker — processes queue without AnomalyDetectionService crash
  6. AttendanceRepository — create_attendance_record_pg works, old Firestore path removed
"""

import asyncio
import json
import os
import sys
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("JWT_SECRET", "test_jwt_secret")
os.environ.setdefault("QR_SECRET_KEY", "test_qr_secret")
os.environ.setdefault("FIREBASE_PROJECT_ID", "test-project")
os.environ.setdefault("GOOGLE_APPLICATION_CREDENTIALS", "/tmp/fake-creds.json")
os.environ.setdefault("REDIS_ENABLED", "false")


# ═══════════════════════════════════════════════════════════════════════════
# 1. AnomalyDetectionService stub
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_anomaly_detection_service_returns_empty_flags():
    from app.services.anomaly_detection_service import AnomalyDetectionService

    flags = await AnomalyDetectionService.analyze_submission(
        student_id="STU001",
        session_id="SES001",
        device_fid="device_abc",
        location_data={"gps": {"latitude": 12.97, "longitude": 77.59}},
    )
    assert flags == [], f"Expected empty flags, got {flags}"


@pytest.mark.asyncio
async def test_anomaly_detection_service_with_none_data():
    from app.services.anomaly_detection_service import AnomalyDetectionService

    flags = await AnomalyDetectionService.analyze_submission(
        student_id="STU002",
        session_id="SES002",
    )
    assert flags == []


# ═══════════════════════════════════════════════════════════════════════════
# 2. AttendanceRepository — PG write, no Firestore path
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_attendance_repository_has_no_firestore_method():
    from app.repositories.attendance_repository import AttendanceRepository

    assert not hasattr(AttendanceRepository, "create_attendance_record"), (
        "Firestore create_attendance_record should have been removed from class"
    )
    assert hasattr(AttendanceRepository, "create_attendance_record_pg"), (
        "PostgreSQL create_attendance_record_pg must exist"
    )


@pytest.mark.asyncio
async def test_attendance_repository_no_collection_name():
    from app.repositories.attendance_repository import AttendanceRepository

    assert not hasattr(AttendanceRepository, "collection_name"), (
        "collection_name (Firestore) should have been removed from class"
    )


# ═══════════════════════════════════════════════════════════════════════════
# 3. attendance/attendance_service.py — record_attendance calls PG not Firestore
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_record_attendance_calls_pg_not_firestore():
    from app.services.attendance.attendance_service import AttendanceService

    svc = AttendanceService.__new__(AttendanceService)
    svc.attendance_repo = MagicMock()
    svc.attendance_repo.create_attendance_record_pg = AsyncMock(return_value=42)

    session = {
        "id": "SES001",
        "faculty_id": "FAC001",
        "section_id": "SEC001",
        "name": "Math 101",
    }
    trust_result = {
        "status": "ACCEPT",
        "score": 95.0,
        "flags": [],
    }

    mock_manager = MagicMock()
    mock_manager.broadcast_to_attendance = AsyncMock()
    mock_manager.broadcast_to_user = AsyncMock()

    with patch(
        "app.services.attendance.attendance_service.AnomalyDetectionService"
    ) as mock_anomaly:
        mock_anomaly.analyze_submission = AsyncMock(return_value=[])

        with patch(
            "app.services.system.websocket_manager.manager", mock_manager
        ):
            with patch(
                "app.services.attendance.attendance_service.ActiveSessionsService",
                create=True,
            ):
                result = await svc.record_attendance(
                    student_id="STU001",
                    session=session,
                    trust_result=trust_result,
                )

    svc.attendance_repo.create_attendance_record_pg.assert_called_once()
    call_kwargs = svc.attendance_repo.create_attendance_record_pg.call_args
    assert call_kwargs.kwargs["session_id"] == "SES001"
    assert call_kwargs.kwargs["student_id"] == "STU001"
    assert call_kwargs.kwargs["status"] == "present"
    assert result["id"] == 42


@pytest.mark.asyncio
async def test_record_attendance_with_anomaly_flags_marks_suspicious():
    from app.services.attendance.attendance_service import AttendanceService

    svc = AttendanceService.__new__(AttendanceService)
    svc.attendance_repo = MagicMock()
    svc.attendance_repo.create_attendance_record_pg = AsyncMock(return_value=43)

    session = {"id": "SES002", "faculty_id": "FAC001", "name": "Class"}
    trust_result = {"status": "ACCEPT", "score": 95.0, "flags": []}

    mock_manager = MagicMock()
    mock_manager.broadcast_to_attendance = AsyncMock()
    mock_manager.broadcast_to_user = AsyncMock()

    with patch(
        "app.services.attendance.attendance_service.AnomalyDetectionService"
    ) as mock_anomaly:
        mock_anomaly.analyze_submission = AsyncMock(
            return_value=["SHARED_DEVICE_DETECTION"]
        )

        with patch(
            "app.services.system.websocket_manager.manager", mock_manager
        ):
                with patch(
                    "app.services.attendance.attendance_service.ActiveSessionsService",
                    create=True,
                ):
                    result = await svc.record_attendance(
                        student_id="STU002",
                        session=session,
                        trust_result=trust_result,
                    )

    call_kwargs = svc.attendance_repo.create_attendance_record_pg.call_args
    assert call_kwargs.kwargs["status"] == "suspicious"


# ═══════════════════════════════════════════════════════════════════════════
# 4. faculty_manual_service — uses PG not Firestore
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_faculty_manual_mark_calls_pg():
    from app.services.attendance.faculty_manual_service import (
        FacultyManualAttendanceService,
    )

    svc = FacultyManualAttendanceService.__new__(FacultyManualAttendanceService)
    svc.attendance_repo = MagicMock()
    svc.attendance_repo.create_attendance_record_pg = AsyncMock(return_value=99)
    svc.MARKED_BY = "manual_faculty"
    svc.CORRECTION_BY = "faculty_correction"

    mock_session_service = MagicMock()
    mock_session_service.get_session_details = AsyncMock(
        return_value={"id": "SES003", "faculty_id": "FAC001"}
    )

    with patch(
        "app.services.auth.session_service.SessionService",
        return_value=mock_session_service,
    ):
        with patch.object(svc, "_check_for_duplicates", new_callable=AsyncMock):
            with patch(
                "app.services.auth.active_sessions_service.ActiveSessionsService",
                create=True,
            ):
                with patch(
                    "app.services.system.websocket_manager.manager"
                ):
                    result = await svc.mark_manual(
                        session_id="SES003",
                        student_id="STU003",
                        faculty_id="FAC001",
                        faculty_email="fac001@test.com",
                    )

    svc.attendance_repo.create_attendance_record_pg.assert_called_once()
    call_kwargs = svc.attendance_repo.create_attendance_record_pg.call_args
    assert call_kwargs.kwargs["session_id"] == "SES003"
    assert call_kwargs.kwargs["student_id"] == "STU003"
    assert call_kwargs.kwargs["status"] == "present"


@pytest.mark.asyncio
async def test_faculty_correction_mark_calls_pg():
    from app.services.attendance.faculty_manual_service import (
        FacultyManualAttendanceService,
    )

    svc = FacultyManualAttendanceService.__new__(FacultyManualAttendanceService)
    svc.attendance_repo = MagicMock()
    svc.attendance_repo.create_attendance_record_pg = AsyncMock(return_value=100)
    svc.MARKED_BY = "manual_faculty"
    svc.CORRECTION_BY = "faculty_correction"

    mock_session_service = MagicMock()
    mock_session_service.get_session_details = AsyncMock(
        return_value={"id": "SES004", "faculty_id": "FAC002"}
    )

    with patch(
        "app.services.auth.session_service.SessionService",
        return_value=mock_session_service,
    ):
        with patch.object(svc, "_check_for_duplicates", new_callable=AsyncMock):
            result = await svc.mark_correction(
                session_id="SES004",
                student_id="STU004",
                faculty_id="FAC002",
                faculty_email="fac002@test.com",
                reason="late_arrival",
                notes="Student arrived 5 min late",
            )

    svc.attendance_repo.create_attendance_record_pg.assert_called_once()
    call_kwargs = svc.attendance_repo.create_attendance_record_pg.call_args
    assert call_kwargs.kwargs["session_id"] == "SES004"
    assert call_kwargs.kwargs["student_id"] == "STU004"
    assert call_kwargs.kwargs["status"] == "present"


# ═══════════════════════════════════════════════════════════════════════════
# 5. BoardAttendanceWorker — processes queue items successfully
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_board_attendance_worker_process_no_crash():
    from app.services.board.board_attendance_worker import BoardAttendanceWorker

    payload = {
        "student_id": "STU005",
        "session": {"id": "SES005", "faculty_id": "FAC001"},
        "trust_result": {
            "status": "ACCEPT",
            "score": 100.0,
            "flags": ["SMARTBOARD_RFID", "HARDWARE_TRUSTED"],
        },
        "location_data": None,
        "device_fid": "SB_room_01",
        "is_offline": False,
    }

    mock_service = MagicMock()
    mock_service.record_attendance = AsyncMock(
        return_value={"id": 1, "status": "present"}
    )

    with patch(
        "app.services.attendance.attendance_service.AttendanceService",
        return_value=mock_service,
    ):
        await BoardAttendanceWorker._process(payload)

    mock_service.record_attendance.assert_called_once()
    call_kwargs = mock_service.record_attendance.call_args
    assert call_kwargs.kwargs["student_id"] == "STU005"
    assert call_kwargs.kwargs["session"]["id"] == "SES005"


# ═══════════════════════════════════════════════════════════════════════════
# 6. session.py sync_offline_vault — no NameError
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_sync_offline_vault_no_name_error():
    """Verify that session.py sync_offline_vault doesn't reference undefined session_id."""
    import ast

    with open("backend/app/api/v1/session.py", "r") as f:
        source = f.read()

    tree = ast.parse(source)

    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "sync_offline_vault":
            func_source = ast.get_source_segment(source, node)
            assert "if session_id:" not in func_source or "session_groups" in func_source, (
                "sync_offline_vault still references bare session_id"
            )
            assert "state_session_id" in func_source, (
                "sync_offline_vault should use state_session_id from session_groups"
            )
            return

    pytest.fail("sync_offline_vault function not found in session.py")


# ═══════════════════════════════════════════════════════════════════════════
# 7. Root-level attendance_service.py is deleted
# ═══════════════════════════════════════════════════════════════════════════


def test_root_level_attendance_service_deleted():
    import os

    path = "backend/app/services/attendance_service.py"
    assert not os.path.exists(path), (
        "Root-level attendance_service.py should have been deleted"
    )


# ═══════════════════════════════════════════════════════════════════════════
# 8. Verify no dangling imports of deleted module
# ═══════════════════════════════════════════════════════════════════════════


def test_no_imports_of_deleted_attendance_service():
    import os

    for root, dirs, files in os.walk("backend/app"):
        for fname in files:
            if not fname.endswith(".py"):
                continue
            fpath = os.path.join(root, fname)
            with open(fpath, "r") as f:
                content = f.read()
            assert "from app.services.attendance_service import" not in content, (
                f"{fpath} still imports from deleted app.services.attendance_service"
            )


# ═══════════════════════════════════════════════════════════════════════════
# 9. Verify no references to BatchWriter
# ═══════════════════════════════════════════════════════════════════════════


def test_no_batch_writer_imports():
    import os

    for root, dirs, files in os.walk("backend/app"):
        for fname in files:
            if not fname.endswith(".py"):
                continue
            fpath = os.path.join(root, fname)
            with open(fpath, "r") as f:
                for i, line in enumerate(f, 1):
                    if "from app.services.batch_writer import" in line:
                        pytest.fail(
                            f"{fpath}:{i} still imports BatchWriter"
                        )


# ═══════════════════════════════════════════════════════════════════════════
# 10. Full flow: attendance_service record_attendance → PG + WebSocket
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_full_flow_board_scan_to_postgres():
    """End-to-end: board scan → AttendanceService.record_attendance → PG write + WS broadcast."""
    from app.services.attendance.attendance_service import AttendanceService

    svc = AttendanceService.__new__(AttendanceService)
    svc.attendance_repo = MagicMock()
    svc.attendance_repo.create_attendance_record_pg = AsyncMock(return_value=77)

    session = {
        "id": "SES_FULL_001",
        "faculty_id": "FAC001",
        "section_id": "SEC_A",
        "name": "Physics Lab",
    }
    trust_result = {
        "status": "ACCEPT",
        "score": 100.0,
        "flags": ["SMARTBOARD_RFID", "HARDWARE_TRUSTED"],
    }

    mock_manager = MagicMock()
    mock_manager.broadcast_to_attendance = AsyncMock()
    mock_manager.broadcast_to_user = AsyncMock()

    with patch(
        "app.services.attendance.attendance_service.AnomalyDetectionService"
    ) as mock_anomaly:
        mock_anomaly.analyze_submission = AsyncMock(return_value=[])

        with patch(
            "app.services.system.websocket_manager.manager", mock_manager
        ):
                with patch(
                    "app.services.attendance.attendance_service.ActiveSessionsService",
                    create=True,
                ):
                    result = await svc.record_attendance(
                        student_id="STU_FULL_001",
                        session=session,
                        trust_result=trust_result,
                        device_fid="SB_room_LH03",
                    )

    assert result["id"] == 77
    assert result["student_id"] == "STU_FULL_001"
    assert result["session_id"] == "SES_FULL_001"
    assert result["status"] == "present"
    assert result["trust_score"] == 100.0
    svc.attendance_repo.create_attendance_record_pg.assert_called_once()
