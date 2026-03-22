"""
Telemetry Service - High-speed metric aggregation and throttled broadcasting.
Supports PRD Requirements for micro-level (Faculty) and macro-level (Admin) telemetry.
"""

import asyncio
import logging
from datetime import datetime, UTC
from typing import Dict, Any, List

from app.services.websocket_manager import manager

logger = logging.getLogger(__name__)


class TelemetryService:
    """
    Aggregates thousands of individual scan events into high-level campus density metrics.
    """

    def __init__(self):
        # Micro-level: session_id -> student_count
        self.session_counters: Dict[str, int] = {}
        
        # Macro-level: Global stats
        self.total_verified_students = 0
        self.active_sessions_count = 0
        
        # Zone-level: zone_name -> occupancy
        self.zone_occupancy: Dict[str, int] = {
            "Engineering Block": 0,
            "Science Block": 0,
            "Library": 0,
            "Main Gate": 0,
            "Cafeteria": 0
        }
        
        # Zone Mapping: classroom_id -> zone_name
        # In a real system, this would be fetched from the Infrastructure DB
        self.zone_map: Dict[str, str] = {
            "4114": "Science Block",
            "4115": "Science Block",
            "LH-1": "Engineering Block",
            "LH-2": "Engineering Block",
            "LIB-MAIN": "Library"
        }

    async def publish_attendance_event(
        self, 
        session_id: str, 
        student_id: str, 
        student_name: str, 
        classroom_id: str = None
    ):
        """
        PRD 1.3: Instant Event Pushing for Faculty.
        Also increments global/zone metrics.
        """
        # 1. Update Counters
        self.session_counters[session_id] = self.session_counters.get(session_id, 0) + 1
        self.total_verified_students += 1
        
        # 2. Update Zone Metrics
        zone = self.zone_map.get(classroom_id, "Engineering Block") # Default fallback
        self.zone_occupancy[zone] = self.zone_occupancy.get(zone, 0) + 1
        
        # 3. Micro-level Broadcast (INSTANT)
        event = {
            "event_type": "STUDENT_JOINED",
            "student_id": student_id,
            "student_name": student_name,
            "timestamp": datetime.now(UTC).isoformat(),
            "session_total": self.session_counters[session_id]
        }
        await manager.broadcast_to_room(f"session_{session_id}", event)

    async def throttled_admin_broadcast(self):
        """
        PRD 2.3: Throttled Broadcasts for Admin Dashboard.
        Interval: 3 seconds.
        """
        while True:
            await asyncio.sleep(3)
            
            # Aggregate Zone Data
            zones_payload = []
            for name, count in self.zone_occupancy.items():
                zones_payload.append({
                    "zone_name": name,
                    "current_occupancy": count,
                    "max_capacity": 1000 # Mock capacity
                })
            
            heatmap_update = {
                "event_type": "CAMPUS_HEATMAP_UPDATE",
                "total_verified": self.total_verified_students,
                "active_sessions": len(manager.rooms),
                "zones": zones_payload,
                "timestamp": datetime.now(UTC).isoformat()
            }
            
            await manager.broadcast_to_global("admin_heatmap", heatmap_update)

# Global Telemetry Instance
telemetry = TelemetryService()
