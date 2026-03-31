
import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db
from app.services.faculty_service import FacultyService

async def run():
    print("🚀 Triggering REAL-TIME Ad-hoc Assignment for FAC03...")
    
    faculty_id = "FAC03"
    assignment_data = {
        "faculty_id": faculty_id,
        "subject_id": "R22A0085", # Professional Skill Development
        "section_id": "ci_2025_a",
        "classroom_id": "room_4114", # Different room
        "date": "2026-03-27",
        "start_time": "11:30",
        "end_time": "12:30",
        "note": "Unexpected class replacement for today's Slot 3"
    }
    
    # 1. Store in Firestore (Ad-hoc sessions)
    doc_ref = await db.collection("adhoc_sessions").add({
        **assignment_data,
        "created_at": datetime.now()
    })
    doc_id = doc_ref[1].id
    
    print(f"✅ Ad-hoc session stored: {doc_id}")
    
    # 2. Trigger REAL-TIME Sync (Cache Eviction + FCM Silent Ping)
    print(f"\n📡 Broadcasting sync triggers for faculty {faculty_id}...")
    sync_result = await FacultyService.invalidate_cache(faculty_id)
    
    print(f"✅ Sync Response: {sync_result}")
    print(f"\n🎉 REAL-TIME UPDATE COMPLETE!")
    print(f"The faculty mobile app will now receive a silent notification to update its schedule.")

if __name__ == "__main__":
    asyncio.run(run())
