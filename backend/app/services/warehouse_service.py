"""
Data Warehouse Service - Star Schema implementation for deep analytics and AI readiness
"""
import logging
from datetime import datetime
from typing import Dict, Any

import firebase_admin
from firebase_admin import firestore
from app.core import firebase

logger = logging.getLogger(__name__)

class WarehouseService:
    @staticmethod
    def _get_db():
        if not firebase_admin._apps:
            firebase.initialize_firebase()
        return firestore.client()

    @staticmethod
    async def ingest_attendance_event(attendance_data: Dict[str, Any]):
        """
        Ingest a raw attendance record into the analytical star schema.
        This denormalizes the event for fast OLAP querying.
        """
        db = WarehouseService._get_db()
        
        student_id = attendance_data.get("student_id")
        session_id = attendance_data.get("session_id")
        
        # 1. Fetch Dimensions (Hydrate)
        student_doc = await db.collection("students").document(student_id).get()
        session_doc = await db.collection("sessions").document(session_id).get()
        
        student_info = student_doc.to_dict() if student_doc.exists else {}
        session_info = session_doc.to_dict() if session_doc.exists else {}
        
        faculty_id = session_info.get("faculty_id")
        classroom_id = session_info.get("classroom_id")
        
        # 2. Prepare Fact Record
        timestamp = attendance_data.get("marked_at", datetime.now())
        
        fact_record = {
            "event_id": attendance_data.get("id"),
            "student_id": student_id,
            "faculty_id": faculty_id,
            "session_id": session_id,
            "classroom_id": classroom_id,
            
            # Measures
            "trust_score": attendance_data.get("trust_score", 0.0),
            "validation_duration_ms": attendance_data.get("verification_data", {}).get("duration_ms", 0),
            "gps_accuracy": attendance_data.get("verification_data", {}).get("gps_accuracy", 0.0),
            
            # Denormalized Student Dim
            "student_dept": student_info.get("department"),
            "student_year": student_info.get("year"),
            
            # Denormalized Session Dim
            "course_code": session_info.get("subject_id"),
            "session_type": session_info.get("type", "lecture"),
            
            # Time Dim Components
            "timestamp": timestamp,
            "hour": timestamp.hour,
            "day_of_week": timestamp.weekday(),
            "week_of_semester": WarehouseService._get_week_of_semester(timestamp),
            "is_exam_week": False, # Future logic
        }
        
        # 3. Store in Analytics Fact Table (Firestore collection)
        # In a real system, this would go to ClickHouse/BigQuery
        await db.collection("fact_attendance_events").document(attendance_data.get("id")).set(fact_record)
        
        logger.info("Warehouse: Ingested attendance event %s into star schema", attendance_data.get("id"))

    @staticmethod
    def _get_week_of_semester(dt: datetime) -> int:
        # Placeholder logic for week numbering
        return dt.isocalendar()[1]
