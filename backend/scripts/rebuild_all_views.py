"""
Utility: Rebuild all Faculty Timetable Views
Pre-computes Tier 2 (Firestore) and Tier 1 (Redis) caches for all faculty members.
Usage: python3 scripts/rebuild_all_views.py
"""

import asyncio
import os
import sys
import logging

# Setup path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.firebase import db
from app.services.faculty_service import FacultyService
from app.core.redis import init_redis, close_redis

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

async def main():
    await init_redis()
    
    print("📀 Starting Global Timetable View Rebuild...")
    
    # 1. Fetch all faculty IDs from 'faculty' collection
    faculty_docs = db.collection("faculty").stream()
    faculty_ids = []
    async for doc in faculty_docs:
        faculty_ids.append(doc.id)
        
    print(f"📊 Found {len(faculty_ids)} faculty members.")
    
    # 2. Rebuild views in parallel chunks to avoid Firestore limits
    chunk_size = 5
    for i in range(0, len(faculty_ids), chunk_size):
        chunk = faculty_ids[i:i + chunk_size]
        print(f"🔄 Processing chunk {i//chunk_size + 1}: {chunk}")
        
        tasks = [FacultyService.rebuild_timetable_view(fid, persist=True) for fid in chunk]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        
        for fid, res in zip(chunk, results):
            if isinstance(res, Exception):
                print(f"  ❌ Error rebuilding {fid}: {res}")
            else:
                print(f"  ✅ Rebuilt {fid}")
                
    print("\n✨ All views rebuilt successfully!")
    await close_redis()

if __name__ == "__main__":
    asyncio.run(main())
