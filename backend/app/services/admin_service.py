"""
Admin Service - Centralized Management Operations
Handles Institutions (Campuses), Departments, and User Onboarding
"""

import logging
from datetime import datetime
from typing import Any

from google.cloud.firestore import SERVER_TIMESTAMP, FieldFilter, Increment

from app.core.firebase import db
from app.schemas.admin_schema import (
    BlockCreate,
    DepartmentCreate,
    FacultyOnboarding,
    InstitutionOnboarding,
    RoomOnboarding,
    SectionCreate,
    StudentOnboarding,
    SubjectCreate,
)
from app.services.audit_service import AuditService

logger = logging.getLogger(__name__)


class AdminService:
    """Service for administrative onboarding tasks"""

    COLLECTION_DEPTS = "departments"
    COLLECTION_INSTS = "campuses"  # Reusing campuses for Institutions

    @staticmethod
    async def create_department(dept: DepartmentCreate) -> str:
        """Register a new academic department"""
        dept_dict = dept.model_dump()
        dept_dict["status"] = "ACTIVE"
        dept_dict["created_at"] = SERVER_TIMESTAMP

        # ID is institution_code (e.g., mrcet_cse)
        doc_id = f"{dept.institution_id}_{dept.code}".lower().replace(" ", "_")

        await db.collection(AdminService.COLLECTION_DEPTS).document(doc_id).set(dept_dict)
        logger.info(f"Department created: {doc_id}")
        return doc_id

    @staticmethod
    async def list_departments(institution_id: str | None = None) -> list[dict[str, Any]]:
        """List all departments, optionally for a specific institution"""
        query = db.collection(AdminService.COLLECTION_DEPTS)
        if institution_id:
            query = query.where(filter=FieldFilter("institution_id", "==", institution_id))

        docs = query.stream()
        results = []
        async for doc in docs:
            results.append({"department_id": doc.id, **doc.to_dict()})
        return results

    @staticmethod
    async def create_block(data: BlockCreate) -> str:
        """Register a physical block within a campus"""
        block_data = data.model_dump()
        block_data["created_at"] = SERVER_TIMESTAMP
        await db.collection("blocks").document(data.block_id).set(block_data)
        logger.info(f"Block created: {data.block_id}")
        return data.block_id

    @staticmethod
    async def create_section(data: SectionCreate) -> str:
        """Register an academic section"""
        section_data = data.model_dump()
        section_data["created_at"] = SERVER_TIMESTAMP
        await db.collection("sections").document(data.section_id).set(section_data)
        logger.info(f"Section created: {data.section_id}")
        return data.section_id

    @staticmethod
    async def create_subject(data: SubjectCreate) -> str:
        """Register a course/subject"""
        subject_data = data.model_dump()
        subject_data["created_at"] = SERVER_TIMESTAMP
        await db.collection("subjects").document(data.subject_id).set(subject_data)
        logger.info(f"Subject created: {data.subject_id}")
        return data.subject_id

    @staticmethod
    async def onboard_institution(data: InstitutionOnboarding) -> str:
        """
        Simplified onboarding of an institution.
        Creates a new Campus record.
        """
        campus_id = data.short_name.lower().replace(" ", "_")

        # Default boundary if lat/long provided, otherwise a placeholder
        center_lat = data.latitude or 17.5615
        center_lon = data.longitude or 78.4485

        # Create a tiny placeholder polygon if none provided (4 points)
        placeholder_poly = [
            {"latitude": center_lat + 0.001, "longitude": center_lon + 0.001},
            {"latitude": center_lat + 0.001, "longitude": center_lon - 0.001},
            {"latitude": center_lat - 0.001, "longitude": center_lon - 0.001},
            {"latitude": center_lat - 0.001, "longitude": center_lon + 0.001},
        ]

        campus_data = {
            "name": data.full_name,
            "address": data.address,
            "city": "Unknown",
            "state": "Unknown",
            "country": "India",
            "status": "ACTIVE",
            "campus_id": campus_id,
            "center_coordinates": {"latitude": center_lat, "longitude": center_lon},
            "boundary_polygon": {"coordinates": placeholder_poly},
            "radius_meters": data.radius,
            "created_at": SERVER_TIMESTAMP,
            "updated_at": SERVER_TIMESTAMP,
        }

        await db.collection(AdminService.COLLECTION_INSTS).document(campus_id).set(campus_data)
        logger.info(f"Institution (Campus) onboarded: {campus_id}")
        return campus_id

    @staticmethod
    async def onboard_student(data: StudentOnboarding) -> str:
        """
        Onboard a student: Creates user and student record.
        Verification: Ensures section_id exists.
        """
        # 0. Academic Integrity Check
        section_ref = db.collection("sections").document(data.section_id)
        if not (await section_ref.get()).exists:
            raise ValueError(f"Section {data.section_id} does not exist.")

        # 1. Create User Record (Auth)
        user_data = {
            "email": data.email,
            "name": data.name,
            "role": "student",
            "created_at": SERVER_TIMESTAMP,
            "updated_at": SERVER_TIMESTAMP,
        }
        await db.collection("users").document(data.email).set(user_data)

        # 2. Create Student Metadata Record
        student_data = data.model_dump()
        student_data["created_at"] = SERVER_TIMESTAMP
        student_data["status"] = "active"

        await db.collection("students").document(data.roll_number).set(student_data)
        logger.info(f"Student onboarded: {data.roll_number}")

        # 3. Update Section Count
        await section_ref.update({"students_count": Increment(1)})

        return data.roll_number

    @staticmethod
    async def onboard_faculty(data: FacultyOnboarding) -> str:
        """
        Onboard a faculty member.
        Verification: Ensures department_id exists.
        """
        import asyncio

        from app.services.faculty_service import FacultyService

        # 0. Integrity Check
        dept_ref = db.collection("departments").document(data.department_id)
        if not (await dept_ref.get()).exists:
            raise ValueError(f"Department {data.department_id} does not exist.")

        user_data = {
            "email": data.email,
            "name": data.name,
            "role": "faculty",
            "department_id": data.department_id,
            "designation": data.designation,
            "created_at": SERVER_TIMESTAMP,
            "updated_at": SERVER_TIMESTAMP,
        }
        await db.collection("users").document(data.email).set(user_data)

        # Phase 4.1: Pre-compute timetable view (Background task)
        asyncio.create_task(FacultyService.rebuild_timetable_view(data.email, persist=True))

        logger.info(f"Faculty onboarded and view rebuild triggered: {data.email}")
        return data.email

    @staticmethod
    async def create_timetable_slot(data: dict) -> str:
        """
        Professional Timetable Slot Creation:
        - Checks room availability (double-booking).
        - Checks faculty availability.
        - Enforces Room Capacity vs Section Size.
        """
        from app.services.academic_assignment_service import AcademicAssignmentService
        from app.services.schedule_service import ScheduleService

        room_id = data["classroom_id"]
        section_id = data["section_id"]
        faculty_emails = data.get("faculty_emails", [])
        day = data["day_of_week"]
        start = data["start_time"]
        end = data["end_time"]

        # 0. Resolve Tenant & Config
        from app.services.config_service import ConfigService

        # Derive tenant from classroom or section (for now room is more authoritative for capacity)
        room_doc = await db.collection("rooms").document(room_id).get()
        tenant_id = room_doc.to_dict().get("institution_id") if room_doc.exists else "default"
        config = await ConfigService.get_institution_config(tenant_id)
        max_margin = config.get("scheduling", {}).get("max_capacity_utilization", 1.15)

        # 1. Capacity Enforcement (Production Gate)
        cap_check = await AcademicAssignmentService.check_capacity(section_id, room_id)
        if not cap_check["is_safe"]:
            error_msg = f"Capacity Warning: Section {section_id} ({cap_check['section_size']} px) exceeds Room {room_id} capacity ({cap_check['room_capacity']} seats)."
            logger.warning(error_msg)
            # Use dynamic safety margin (e.g. 1.2 for 120%)
            if cap_check["utilization_rate"] > (max_margin * 100):
                raise ValueError(
                    f"Room {room_id} is severely undersized for this section. Limit: {max_margin * 100}%. Current: {cap_check['utilization_rate']:.1f}%"
                )

        # 2. Conflict Detection: Room
        if not await ScheduleService.check_room_availability(room_id, day, start, end):
            raise ValueError(f"Room {room_id} is already occupied during this time.")

        # 3. Conflict Detection: Faculty
        for email in faculty_emails:
            if not await ScheduleService.check_faculty_availability(email, day, start, end):
                raise ValueError(
                    f"Faculty {email} is already teaching another class during this time."
                )

        # 4. Success: Create Slot
        slot_id = f"{day[:3].upper()}_{start.replace(':','')}_{section_id}".lower()
        data["created_at"] = SERVER_TIMESTAMP
        await db.collection("timetable_slots").document(slot_id).set(data)

        return slot_id

    @staticmethod
    async def create_slot_template(tenant_id: str, data: dict) -> str:
        """
        Create a reusable slot template (e.g. P1, Lab Block).
        """
        template_id = data.get("template_code", f"tpl_{data['start_time'].replace(':','')}").lower()
        template_ref = (
            db.collection("campuses")
            .document(tenant_id)
            .collection("slot_templates")
            .document(template_id)
        )

        await template_ref.set({**data, "tenant_id": tenant_id, "created_at": SERVER_TIMESTAMP})

        logger.info("📐 Slot Template Created: %s for %s", template_id, tenant_id)
        return template_id

    @staticmethod
    async def list_slot_templates(tenant_id: str) -> list[dict]:
        """
        List all reusable slot templates for a tenant.
        """
        templates_ref = db.collection("campuses").document(tenant_id).collection("slot_templates")
        docs = templates_ref.stream()

        return [{"id": d.id, **d.to_dict()} async for d in docs]

    @staticmethod
    async def register_room_complete(data: RoomOnboarding) -> str:
        """Register a room with full infrastructure details"""
        import secrets

        # Generate a unique room secret for deterministic handshake (v4.1)
        # This will be shared with the SmartBoard during sync.
        room_secret = secrets.token_hex(32)

        room_data = {
            "room_id": data.room_id,
            "building": data.building,
            "floor": data.floor,
            "institution_id": data.institution_id,
            "location": {
                "latitude": data.latitude,
                "longitude": data.longitude,
                "campus_id": data.institution_id,
            },
            "infrastructure": {
                "wifi_bssids": [b.lower() for b in data.wifi_bssids],
                "bluetooth_beacons": data.ble_beacons,
            },
            "room_secret": room_secret,
            "status": "active",
            "created_at": SERVER_TIMESTAMP,
        }

        await db.collection("rooms").document(data.room_id).set(room_data)

        # Also register individual Wi-Fi APs for the Trust Engine
        for bssid in data.wifi_bssids:
            wifi_doc = {
                "display_name": f"{data.room_id} AP",
                "ssid": "IntelliAttend_WiFi",
                "bssid": bssid.lower(),
                "room_id": data.room_id,
                "status": "ACTIVE",
                "created_at": SERVER_TIMESTAMP,
            }
            await db.collection("infrastructure_wifi").document(bssid.lower().replace(":", "")).set(
                wifi_doc
            )

        logger.info(f"Room and infrastructure registered: {data.room_id}")

    @staticmethod
    async def force_clear_device(identifier: str, actor_id: str, reason: str) -> bool:
        """
        HARD RECOVERY: Senior Admin action to completely wipe a user's device binding.
        Used when a device is lost, stolen, or compromised.
        """
        from app.schemas.security_schema import SecurityEventCreate
        from app.services.security_alert_service import SecurityAlertService

        # 1. Standardize identifier (Emails are primary doc IDs)
        target_id = identifier.strip().lower()

        user_ref = db.collection("users").document(target_id)
        user_doc = await user_ref.get()
        if not user_doc.exists:
            return False

        # 2. Wipe Binding
        await user_ref.update(
            {
                "device_id": None,
                "last_registration_at": None,
                "permit_swap": True,  # Allow immediate re-reg
                "updated_at": SERVER_TIMESTAMP,
            }
        )

        # 3. Audit Trail
        alert_event = SecurityEventCreate(
            event_type="UNAUTHORIZED_ACCESS",  # Re-used as a 'Manual Override' type
            user_id=target_id,
            description=f"ADMIN FORCE CLEAR: Device binding wiped by {actor_id}. Reason: {reason}",
            severity="MEDIUM",
            metadata={"actor": actor_id, "action": "FORCE_CLEAR"},
        )
        await SecurityAlertService.log_and_notify(alert_event)

        logger.info("🛠️ Force Clear: Device binding wiped for %s by Admin %s", target_id, actor_id)
        return True

    @staticmethod
    async def list_security_events(limit: int = 50, unresolved_only: bool = False) -> list[dict]:
        """
        Institutional Audit: List all security violations for the Admin Dashboard.
        """
        from app.services.security_alert_service import SecurityAlertService

        return await SecurityAlertService.list_events(limit, unresolved_only)

    @staticmethod
    async def permit_device_swap(identifier: str, actor_id: str) -> bool:
        """
        Administrative Action: Permits a device migration by clearing binding and bypassing cooldown.
        """
        from datetime import timedelta

        # 1. Standardize identifier
        target_id = identifier.strip().lower()
        if "@mrcet.ac.in" in target_id and not target_id.endswith("@mrcet.ac.in"):
            pass  # Fallback for Roll Numbers
        elif "@" not in target_id:
            target_id = target_id.lower()  # Roll number

        # In v4.0, 'users' collection is the source of truth for bindings
        user_ref = db.collection("users").document(target_id)
        user_doc = await user_ref.get()

        if not user_doc.exists:
            # Try searching by email field if identifier was a roll number
            query = (
                db.collection("users").where(filter=FieldFilter("email", "==", target_id)).limit(1)
            )
            docs = [d async for d in query.stream()]
            if docs:
                user_ref = docs[0].reference
            else:
                return False

        # 2. Reset Binding and Set Bypass Flag
        # Cooldown is bypassed by setting bypass_cooldown_until to 1 hour in the future
        bypass_expiry = datetime.utcnow() + timedelta(hours=1)

        update_payload = {
            "device_fingerprint": None,
            "device_id": None,
            "device_brand": None,
            "device_model": None,
            "is_registered": False,
            "bypass_cooldown_until": bypass_expiry,
            "updated_at": SERVER_TIMESTAMP,
        }

        await user_ref.update(update_payload)

        # 3. Log Audit
        await AuditService.log_action(
            actor_id=actor_id,
            action_type="ADMIN_PERMIT_DEVICE_SWAP",
            resource="USER",
            resource_id=target_id,
            details={"bypass_expiry": bypass_expiry.isoformat()},
        )

        logger.info(
            "🛠️ Admin %s PERMITTED device swap for %s (Until: %s)",
            actor_id,
            target_id,
            bypass_expiry,
        )
        return True

    @staticmethod
    async def get_snapshot() -> dict[str, Any]:
        """Fetch a full snapshot of the enterprise hierarchy"""
        snapshot = {
            "campuses": [doc.to_dict() async for doc in db.collection("campuses").stream()],
            "departments": [doc.to_dict() async for doc in db.collection("departments").stream()],
            "blocks": [doc.to_dict() async for doc in db.collection("blocks").stream()],
            "rooms": [doc.to_dict() async for doc in db.collection("rooms").stream()],
            "sections": [doc.to_dict() async for doc in db.collection("sections").stream()],
            "subjects": [doc.to_dict() async for doc in db.collection("subjects").stream()],
            # list_documents is not available on AsyncCollectionReference in some versions or mapped differently
            # For simplicity and correctness with AsyncClient, we stream and count
            "students_count": len([d async for d in db.collection("students").stream()]),
            "faculty_count": len(
                [
                    doc
                    async for doc in db.collection("users")
                    .where(filter=FieldFilter("role", "==", "faculty"))
                    .stream()
                ]
            ),
            "wifi_count": len([d async for d in db.collection("infrastructure_wifi").stream()]),
        }
        return snapshot

    @staticmethod
    async def list_students(limit: int = 100) -> list[dict]:
        """List all students (limited)"""
        docs = db.collection("students").limit(limit).stream()
        return [doc.to_dict() async for doc in docs]

    @staticmethod
    async def list_faculty(limit: int = 100) -> list[dict]:
        """List all faculty members (limited)"""
        docs = db.collection("users").where(filter=FieldFilter("role", "==", "faculty")).limit(limit).stream()
        return [doc.to_dict() async for doc in docs]

    @staticmethod
    async def list_smartboards(institution_id: str) -> list[dict]:
        """
        List all hardware assigned to a specific college/campus.
        Interfaces with SmartBoardService for hardware-level data.
        """
        from app.services.smartboard_service import SmartBoardService

        return await SmartBoardService.list_institutional_hardware(institution_id)

    @staticmethod
    async def update_smartboard_status(
        device_id: str, status: str, admin_id: str, reason: str = None
    ) -> bool:
        """
        Update the operational status of a SmartBoard (Approve, Flag, or Maintenance).
        """
        from app.services.smartboard_service import SmartBoardService

        doc_ref = db.collection(SmartBoardService.COLLECTION_NAME).document(device_id)
        doc = await doc_ref.get()

        if not doc.exists:
            return False

        update_payload = {
            "status": status,
            "status_reason": reason,
            "last_audit_by": admin_id,
            "last_audit_at": SERVER_TIMESTAMP,
        }

        await doc_ref.update(update_payload)
        logger.info("📐 SmartBoard %s Status Updated: %s by %s", device_id[:8], status, admin_id)
        return True
