import asyncio
import os
import sys
from datetime import datetime, UTC
from uuid import uuid4
from unittest.mock import MagicMock, AsyncMock

# Add project root to path
sys.path.append(os.getcwd())

# Mock firebase before importing app components
mock_db = MagicMock()
sys.modules['app.core.firebase'] = MagicMock(db=mock_db, SERVER_TIMESTAMP=datetime.utcnow())

from app.services.resolution_service import ResolutionService
from app.services.attendance_service import AttendanceService
from app.services.token_validator import TokenValidator

async def test_store_and_forward():
    print("🚀 Starting Store & Forward Resolution Engine Verification...")
    print("=" * 70)

    # 1. Setup Mocks
    mock_session_repo = AsyncMock()
    mock_scan_repo = AsyncMock()
    mock_audit_repo = AsyncMock()
    mock_attendance_service = AsyncMock()
    
    # Mock TokenValidator to return a fixed seed
    TokenValidator.parse_qr_format = MagicMock(return_value=MagicMock(session_id="JA-104-X7B"))

    res_service = ResolutionService(
        session_repo=mock_session_repo,
        scan_repo=mock_scan_repo,
        audit_repo=mock_audit_repo,
        attendance_service=mock_attendance_service
    )

    # --- SCENARIO 1: NORMAL SYNC (Faculty then Student) ---
    print("\n--- SCENARIO 1: Normal Sync (Faculty then Student) ---")
    
    faculty_payload = {
        "local_session_id": str(uuid4()),
        "faculty_id": "prof_smith",
        "class_id": "CS101",
        "crypto_seed": "JA-104-X7B",
        "local_timestamp": datetime.now(UTC)
    }
    
    # Faculty Syncs
    print("1. Faculty syncing session seed...")
    mock_scan_repo.get_pending_scans_by_seed.return_value = []
    await res_service.process_faculty_sync(faculty_payload)
    mock_session_repo.create.assert_called()
    
    # Student Syncs
    print("2. Student syncing scan...")
    student_payload = {
        "local_scan_id": str(uuid4()),
        "student_id": "stud_001",
        "encrypted_qr_payload": "IATT::dummy::sig",
        "local_timestamp": datetime.now(UTC),
        "hardware_id": "HW-STUD-001"
    }
    mock_session_repo.get_by_seed.return_value = faculty_payload
    await res_service.process_student_sync(student_payload)
    
    # Verify Resolution
    mock_attendance_service.record_attendance.assert_called()
    print("✅ Normal sync resolved immediately.")

    # --- SCENARIO 2: ORPHANED SYNC (Student then Faculty) ---
    print("\n--- SCENARIO 2: Orphaned Sync (Student arrives first) ---")
    
    # Reset mocks
    mock_attendance_service.record_attendance.reset_mock()
    
    student_orphan = {
        "local_scan_id": str(uuid4()),
        "student_id": "stud_002",
        "encrypted_qr_payload": "IATT::dummy::sig",
        "local_timestamp": datetime.now(UTC),
        "hardware_id": "HW-STUD-002"
    }
    
    # Student Syncs first
    print("1. Student syncing (Faculty seed missing)...")
    mock_session_repo.get_by_seed.return_value = None
    await res_service.process_student_sync(student_orphan)
    mock_scan_repo.create.assert_called_with(student_orphan, doc_id=student_orphan["local_scan_id"])
    assert student_orphan["status"] == "pending"
    print("✅ Student scan marked as PENDING.")
    
    # Faculty Syncs later
    print("2. Faculty syncing seed later...")
    faculty_late = {
        "local_session_id": str(uuid4()),
        "faculty_id": "prof_smith",
        "class_id": "CS101",
        "crypto_seed": "JA-104-X7B",
        "local_timestamp": datetime.now(UTC)
    }
    mock_scan_repo.get_pending_scans_by_seed.return_value = [student_orphan]
    await res_service.process_faculty_sync(faculty_late)
    
    # Verify Resolution
    mock_attendance_service.record_attendance.assert_called()
    print("✅ Orphaned scan resolved after faculty sync.")

    # --- SCENARIO 3: TIME DRIFT REJECTION ---
    print("\n--- SCENARIO 3: Time-Drift Rejection (> 2 mins) ---")
    mock_attendance_service.record_attendance.reset_mock()
    
    student_drifted = {
        "local_scan_id": str(uuid4()),
        "student_id": "stud_003",
        "encrypted_qr_payload": "IATT::dummy::sig",
        "local_timestamp": datetime(2026, 3, 21, 10, 0, 0, tzinfo=UTC),
        "hardware_id": "HW-STUD-003"
    }
    
    faculty_ref = {
        "local_session_id": str(uuid4()),
        "faculty_id": "prof_smith",
        "class_id": "CS101",
        "crypto_seed": "JA-104-X7B",
        "local_timestamp": datetime(2026, 3, 21, 10, 10, 0, tzinfo=UTC) # 10 mins apart
    }
    
    print("Resolving scan with 10-minute drift...")
    await res_service.resolve_scan(student_drifted, faculty_ref)
    
    # Verify Rejection
    mock_attendance_service.record_attendance.assert_not_called()
    assert student_drifted["status"] == "rejected_time_drift"
    print("✅ Scan rejected due to excessive time drift.")

    print("\n✨ All Store & Forward Resolution Engine scenarios verified!")

if __name__ == "__main__":
    asyncio.run(test_store_and_forward())
