"""
Admin Service - Centralized Management Operations
Handles Institutions (Campuses), Departments, and User Onboarding
"""

import logging
from datetime import datetime
from typing import Any

from google.cloud.firestore import SERVER_TIMESTAMP, FieldFilter, Increment

from app.core.firebase import db
from app.utils.sanitize import sanitize_text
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
from app.services.monitoring.audit_service import AuditService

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
            "name": sanitize_text(data.name),
            "role": "student",
            "created_at": SERVER_TIMESTAMP,
            "updated_at": SERVER_TIMESTAMP,
        }
        await db.collection("users").document(data.email).set(user_data)

        # 2. Create Student Metadata Record
        student_data = data.model_dump()
        student_data["name"] = sanitize_text(data.name)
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

        from app.services.academic.faculty_service import FacultyService

        # 0. Integrity Check
        dept_ref = db.collection("departments").document(data.department_id)
        if not (await dept_ref.get()).exists:
            raise ValueError(f"Department {data.department_id} does not exist.")

        user_data = {
            "email": data.email,
            "name": sanitize_text(data.name),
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
        from app.services.academic.academic_assignment_service import AcademicAssignmentService
        from app.services.academic.schedule_service import ScheduleService

        room_id = data["classroom_id"]
        section_id = data["section_id"]
        faculty_emails = data.get("faculty_emails", [])
        day = data["day_of_week"]
        start = data["start_time"]
        end = data["end_time"]

        # 0. Resolve Tenant & Config
        from app.services.infra.config_service import ConfigService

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

        # 4. Success: Create Assignment (new schema) + Legacy Slot
        slot_id = f"{day[:3].upper()}_{start.replace(':','')}_{section_id}".lower()

        # Write to new timetable_assignments collection
        assignment_data = {
            "section_id": section_id,
            "day_of_week": day,
            "slot_id": data.get("slot_definition_id", ""),
            "subject_id": data.get("subject_id", ""),
            "subject_name": data.get("subject_name", ""),
            "classroom_id": data.get("classroom_id", ""),
            "faculty_emails": data.get("faculty_emails", []),
            "faculty_id": data.get("faculty_id", data.get("faculty_emails", [None])[0] if data.get("faculty_emails") else ""),
            "faculty_name": data.get("faculty_name", ""),
            "class_type": "Lab" if data.get("is_lab") else "Lecture",
            "is_lab": bool(data.get("is_lab", False)),
            "created_at": SERVER_TIMESTAMP,
        }
        await db.collection("timetable_assignments").document(slot_id).set(assignment_data)
        logger.info("Timetable assignment created: %s", slot_id)

        # Legacy write (backward compatibility)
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
        """Register a room with basic details"""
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
            "room_secret": room_secret,
            "status": "active",
            "created_at": SERVER_TIMESTAMP,
        }

        await db.collection("rooms").document(data.room_id).set(room_data)

        logger.info(f"Room registered: {data.room_id}")

    @staticmethod
    async def force_clear_device(identifier: str, actor_id: str, reason: str) -> bool:
        """
        HARD RECOVERY: Senior Admin action to completely wipe a user's device binding.
        Used when a device is lost, stolen, or compromised.
        """
        from app.schemas.security_schema import SecurityEventCreate
        from app.services.security.security_alert_service import SecurityAlertService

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
    async def full_account_recovery(identifier: str, actor_id: str, reason: str) -> tuple[bool, str]:
        """
        COMPLETE ACCOUNT RECOVERY: One-shot reset for total lockout scenarios.

        Performs all of the following atomically:
        1. Generates a cryptographically secure temporary password
        2. Updates Firebase Auth password (if firebase_uid exists) or Firestore hash
        3. Clears device binding (device_id, fingerprint)
        4. Revokes all active sessions/tokens
        5. Sets account to ACTIVE status
        6. Sets permit_swap for immediate device registration
        7. Sends security alert email to the user's registered email
        8. Logs full audit trail

        Returns (success, temp_password).
        """
        import secrets
        import string

        from firebase_admin import auth as firebase_auth

        from app.core.firebase import SERVER_TIMESTAMP
        from app.core.security import get_password_hash
        from app.services.auth.token_blacklist_service import TokenBlacklistService
        from app.utils.email_utils import send_security_alert_email

        target_id = identifier.strip().lower()
        user_ref = db.collection("users").document(target_id)
        user_doc = await user_ref.get()

        if not user_doc.exists:
            return False, ""

        user_data = user_doc.to_dict()
        firebase_uid = user_data.get("firebase_uid")
        user_email = user_data.get("email", target_id)

        # 1. Generate a strong temporary password
        alphabet = string.ascii_letters + string.digits + "!@#$%^&*"
        temp_password = "".join(secrets.choice(alphabet) for _ in range(16))
        # Ensure at least one of each type
        temp_password = (
            secrets.choice(string.ascii_lowercase)
            + secrets.choice(string.ascii_uppercase)
            + secrets.choice(string.digits)
            + secrets.choice("!@#$%^&*")
            + temp_password
        )

        # 2. Update password (Firebase Auth if migrated, Firestore otherwise)
        if firebase_uid:
            try:
                firebase_auth.update_user(firebase_uid, password=temp_password)
                await user_ref.update({
                    "password_hash": None,
                    "updated_at": SERVER_TIMESTAMP,
                })
            except Exception as e:
                logger.error("Firebase Auth update failed for %s: %s", target_id, e)
        else:
            hashed = get_password_hash(temp_password)
            await user_ref.update({
                "password_hash": hashed,
                "updated_at": SERVER_TIMESTAMP,
            })

        # 3. Clear device binding
        await user_ref.update({
            "device_id": None,
            "device_fingerprint": None,
            "registered_device_fingerprint": None,
            "last_registration_at": None,
            "permit_swap": True,
            "account_status": "ACTIVE",
            "status": "ACTIVE",
            "updated_at": SERVER_TIMESTAMP,
        })

        # 4. Revoke all active sessions
        if firebase_uid:
            try:
                await TokenBlacklistService.revoke_all_user_tokens(uid=firebase_uid)
            except Exception as e:
                logger.error("Token revocation failed for %s: %s", target_id, e)

        # 5. Security alert to the user's email
        try:
            await send_security_alert_email(
                to_email=user_email,
                subject="Account Recovery Initiated — IntelliAttend",
                body=(
                    f"Your account ({target_id}) has been recovered by an administrator.\n\n"
                    f"A temporary password has been set. Please log in with the "
                    f"temporary password provided by your administrator and register "
                    f"your device immediately.\n\n"
                    f"If you did not request this recovery, please contact your "
                    f"institution's IT department immediately.\n\n"
                    f"Reason given: {reason}\n"
                ),
            )
        except Exception as e:
            logger.warning("Security alert email failed for %s: %s", target_id, e)

        # 6. Audit trail
        from app.schemas.security_schema import SecurityEventCreate
        from app.services.security.security_alert_service import SecurityAlertService

        alert_event = SecurityEventCreate(
            event_type="UNAUTHORIZED_ACCESS",
            user_id=target_id,
            description=f"FULL ACCOUNT RECOVERY by {actor_id}. Reason: {reason}",
            severity="HIGH",
            metadata={
                "actor": actor_id,
                "action": "FULL_ACCOUNT_RECOVERY",
                "firebase_uid_present": bool(firebase_uid),
            },
        )
        await SecurityAlertService.log_and_notify(alert_event)

        await AuditService.log_action(
            actor_id=actor_id,
            action_type="ADMIN_FULL_ACCOUNT_RECOVERY",
            resource="AUTH",
            resource_id=target_id,
            details={
                "reason": reason,
                "firebase_uid_present": bool(firebase_uid),
                "device_cleared": True,
                "sessions_revoked": bool(firebase_uid),
                "actor": actor_id,
            },
        )

        logger.info(
            "Full account recovery completed for %s by Admin %s. Reason: %s",
            target_id, actor_id, reason,
        )
        return True, temp_password

    @staticmethod
    async def list_security_events(limit: int = 50, unresolved_only: bool = False) -> list[dict]:
        """
        Institutional Audit: List all security violations for the Admin Dashboard.
        """
        from app.services.security.security_alert_service import SecurityAlertService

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
        """Fetch a full snapshot of the enterprise hierarchy in parallel"""
        import asyncio

        # 1. Define list fetchers
        async def fetch_collection(name: str):
            docs = db.collection(name).stream()
            return [doc.to_dict() async for doc in docs]

        # 2. Define count fetchers (high-performance aggregations)
        async def count_collection(name: str, filters: list = None):
            query = db.collection(name)
            if filters:
                for f in filters:
                    query = query.where(filter=f)
            # count().get() returns a list with one item containing the count
            aggregation = await query.count().get()
            return aggregation[0][0].value

        # 3. Execute all in parallel
        tasks = [
            fetch_collection("campuses"),
            fetch_collection("departments"),
            fetch_collection("blocks"),
            fetch_collection("rooms"),
            fetch_collection("sections"),
            fetch_collection("subjects"),
            count_collection("students"),
            count_collection("users", [FieldFilter("role", "==", "faculty")]),
        ]

        results = await asyncio.gather(*tasks)

        return {
            "campuses": results[0],
            "departments": results[1],
            "blocks": results[2],
            "rooms": results[3],
            "sections": results[4],
            "subjects": results[5],
            "students_count": results[6],
            "faculty_count": results[7],
        }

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
        from app.services.board.smartboard_service import SmartBoardService

        return await SmartBoardService.list_institutional_hardware(institution_id)

    @staticmethod
    async def update_smartboard_status(
        device_id: str, status: str, admin_id: str, reason: str = None
    ) -> bool:
        """
        Update the operational status of a SmartBoard (Approve, Flag, or Maintenance).
        """
        from app.services.board.smartboard_service import SmartBoardService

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
