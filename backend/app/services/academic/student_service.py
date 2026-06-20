"""
Student Service - Aggregates all student-related data
Acts as a unified data source for the mobile app
"""

import asyncio
import logging
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo


from app.services.academic.schedule_service import ScheduleService

logger = logging.getLogger(__name__)


class StudentService:
    @staticmethod
    async def get_full_profile(student_id: str) -> dict[str, Any]:
        """
        Fetches everything about a student in one call:
        - Profile (Normalized & Schema-verified)
        - Section Details
        - Today's Timetable
        """
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def _fetch_timetable_for_section(
        section_id: str, day_name: str
    ) -> list[dict[str, Any]]:
        """Fetch timetable for a section using new schema with legacy fallback."""
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def get_by_roll_number(roll_number: str) -> dict[str, Any] | None:
        """Fetch student by roll number (Secondary lookup)."""
        raise NotImplementedError("PostgreSQL migration pending")
