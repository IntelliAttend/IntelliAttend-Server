"""
Admin Service - Centralized Management Operations
Handles Institutions (Campuses), Departments, and User Onboarding
"""

import logging
from typing import Any

from app.core.firebase import SERVER_TIMESTAMP, db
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

logger = logging.getLogger(__name__)


class AdminService:
    """ Service for administrative onboarding tasks """

    COLLECTION_DEPTS = "departments"
    COLLECTION_INSTS = "campuses"  # Reusing campuses for Institutions

    @staticmethod
    async def create_department(dept: DepartmentCreate) -> str:
        """ Register a new academic department """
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
        """ List all departments, optionally for a specific institution """
        query = db.collection(AdminService.COLLECTION_DEPTS)
        if institution_id:
            query = query.where("institution_id", "==", institution_id)

        docs = query.stream()
        results = []
        async for doc in docs:
            results.append({"department_id": doc.id, **doc.to_dict()})
        return results

    @staticmethod
    async def create_block(data: BlockCreate) -> str:
        """ Register a physical block within a campus """
        block_data = data.model_dump()
        block_data["created_at"] = SERVER_TIMESTAMP
        await db.collection("blocks").document(data.block_id).set(block_data)
        logger.info(f"Block created: {data.block_id}")
        return data.block_id

    @staticmethod
    async def create_section(data: SectionCreate) -> str:
        """ Register an academic section """
        section_data = data.model_dump()
        section_data["created_at"] = SERVER_TIMESTAMP
        await db.collection("sections").document(data.section_id).set(section_data)
        logger.info(f"Section created: {data.section_id}")
        return data.section_id

    @staticmethod
    async def create_subject(data: SubjectCreate) -> str:
        """ Register a course/subject """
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
            "updated_at": SERVER_TIMESTAMP
        }

        await db.collection(AdminService.COLLECTION_INSTS).document(campus_id).set(campus_data)
        logger.info(f"Institution (Campus) onboarded: {campus_id}")
        return campus_id

    @staticmethod
    async def onboard_student(data: StudentOnboarding) -> str:
        """ 
        Onboard a student: Creates user and student record.
        """
        # 1. Create User Record (Auth)
        user_data = {
            "email": data.email,
            "name": data.name,
            "role": "student",
            "created_at": SERVER_TIMESTAMP,
            "updated_at": SERVER_TIMESTAMP
        }
        await db.collection("users").document(data.email).set(user_data)

        # 2. Create Student Metadata Record
        student_data = data.model_dump()
        student_data["created_at"] = SERVER_TIMESTAMP
        student_data["status"] = "active"

        await db.collection("students").document(data.roll_number).set(student_data)
        logger.info(f"Student onboarded: {data.roll_number}")
        return data.roll_number

    @staticmethod
    async def onboard_faculty(data: FacultyOnboarding) -> str:
        """ Onboard a faculty member """
        from app.services.faculty_service import FacultyService
        import asyncio

        user_data = {
            "email": data.email,
            "name": data.name,
            "role": "faculty",
            "department_id": data.department_id,
            "designation": data.designation,
            "created_at": SERVER_TIMESTAMP,
            "updated_at": SERVER_TIMESTAMP
        }
        await db.collection("users").document(data.email).set(user_data)
        
        # Phase 4.1: Pre-compute timetable view (Background task)
        asyncio.create_task(FacultyService.rebuild_timetable_view(data.email, persist=True))
        
        logger.info(f"Faculty onboarded and view rebuild triggered: {data.email}")
        return data.email

    @staticmethod
    async def register_room_complete(data: RoomOnboarding) -> str:
        """ Register a room with full infrastructure details """
        room_data = {
            "room_id": data.room_id,
            "building": data.building,
            "floor": data.floor,
            "institution_id": data.institution_id,
            "location": {
                "latitude": data.latitude,
                "longitude": data.longitude,
                "campus_id": data.institution_id
            },
            "infrastructure": {
                "wifi_bssids": [b.lower() for b in data.wifi_bssids],
                "bluetooth_beacons": data.ble_beacons
            },
            "status": "active",
            "created_at": SERVER_TIMESTAMP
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
                "created_at": SERVER_TIMESTAMP
            }
            await db.collection("infrastructure_wifi").document(bssid.lower().replace(":", "")).set(wifi_doc)

        logger.info(f"Room and infrastructure registered: {data.room_id}")

    @staticmethod
    async def get_snapshot() -> dict[str, Any]:
        """ Fetch a full snapshot of the enterprise hierarchy """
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
            "faculty_count": len([doc async for doc in db.collection("users").where("role", "==", "faculty").stream()]),
            "wifi_count": len([d async for d in db.collection("infrastructure_wifi").stream()])
        }
        return snapshot

