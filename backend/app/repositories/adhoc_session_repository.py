"""
Ad-hoc Session Repository - Handles specific date-based session assignments
"""

from typing import Any
from app.repositories.base_repository import BaseRepository

class AdhocSessionRepository(BaseRepository):
    """Repository for ad-hoc session assignments"""
    
    collection_name = "adhoc_sessions"

    async def get_by_faculty(self, faculty_id: str, date: str | None = None) -> list[dict[str, Any]]:
        """
        Get ad-hoc sessions for a faculty member
        
        Args:
            faculty_id: UID of the faculty
            date: Optional specific date in YYYY-MM-DD format
        """
        filters = {"faculty_id": faculty_id}
        if date:
            filters["date"] = date
            
        return await self.find_many(filters=filters, order_by="start_time")
