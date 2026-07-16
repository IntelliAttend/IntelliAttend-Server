#!/usr/bin/env python3
"""
Seed script: AI Department Rooms and Timetable Alignment
=========================================================
Aligns sections A, B, C, D, E of CSE-AIML with their respective rooms:
- IV-A (CSE-AIML-A_2026) -> S.F-4210 (room_4210)
- IV-B (CSE-AIML-B_2026) -> 4211 (room_4211)
- IV-C (CSE-AIML-C_2026) -> 4213 (room_4213)
- IV-D (CSE-AIML-D_2026) -> 4214 (room_4214)
- IV-E (CSE-AIML-E_2026) -> 4215 (room_4215)
"""

import asyncio
import os
import sys
from datetime import datetime, timezone

# Add backend to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+asyncpg://intelliattend:intelliattend_dev@localhost:5432/intelliattend_school"
)

async def main():
    print(f"Connecting to database: {DATABASE_URL}")
    engine = create_async_engine(DATABASE_URL, echo=True)

    async with engine.begin() as conn:
        print("\n--- Step 1: Create or Update Rooms ---")
        
        # 1. Update room_4210 (S.F-4210)
        await conn.execute(
            text("""
                INSERT INTO rooms (id, institution_id, department_id, room_number, building, floor, latitude, longitude, geofence_radius, status, created_at, updated_at)
                VALUES ('room_4210', 'mrcet', 'dept_ci_001', 'S.F-4210', 'Block 4', '2', 17.5569, 78.5622, 100, 'active', NOW(), NOW())
                ON CONFLICT (id) DO UPDATE SET
                    room_number = 'S.F-4210',
                    department_id = 'dept_ci_001',
                    floor = '2',
                    building = 'Block 4',
                    updated_at = NOW();
            """)
        )

        # 2. Update room_4211 (4211)
        await conn.execute(
            text("""
                INSERT INTO rooms (id, institution_id, department_id, room_number, building, floor, latitude, longitude, geofence_radius, status, created_at, updated_at)
                VALUES ('room_4211', 'mrcet', 'dept_ci_001', '4211', 'Block 4', '2', 17.5570, 78.5623, 100, 'active', NOW(), NOW())
                ON CONFLICT (id) DO UPDATE SET
                    department_id = 'dept_ci_001',
                    floor = '2',
                    building = 'Block 4',
                    updated_at = NOW();
            """)
        )

        # 3. Create room_4213 (4213)
        await conn.execute(
            text("""
                INSERT INTO rooms (id, institution_id, department_id, room_number, building, floor, latitude, longitude, geofence_radius, status, created_at, updated_at)
                VALUES ('room_4213', 'mrcet', 'dept_ci_001', '4213', 'Block 4', '2', 17.5571, 78.5624, 100, 'active', NOW(), NOW())
                ON CONFLICT (id) DO UPDATE SET
                    department_id = 'dept_ci_001',
                    floor = '2',
                    building = 'Block 4',
                    updated_at = NOW();
            """)
        )

        # 4. Create room_4214 (4214)
        await conn.execute(
            text("""
                INSERT INTO rooms (id, institution_id, department_id, room_number, building, floor, latitude, longitude, geofence_radius, status, created_at, updated_at)
                VALUES ('room_4214', 'mrcet', 'dept_ci_001', '4214', 'Block 4', '2', 17.5572, 78.5625, 100, 'active', NOW(), NOW())
                ON CONFLICT (id) DO UPDATE SET
                    department_id = 'dept_ci_001',
                    floor = '2',
                    building = 'Block 4',
                    updated_at = NOW();
            """)
        )

        # 5. Update room_4215 (4215)
        await conn.execute(
            text("""
                INSERT INTO rooms (id, institution_id, department_id, room_number, building, floor, latitude, longitude, geofence_radius, status, created_at, updated_at)
                VALUES ('room_4215', 'mrcet', 'dept_ci_001', '4215', 'Block 4', '2', 17.5573, 78.5626, 100, 'active', NOW(), NOW())
                ON CONFLICT (id) DO UPDATE SET
                    department_id = 'dept_ci_001',
                    floor = '2',
                    building = 'Block 4',
                    updated_at = NOW();
            """)
        )
        print("✅ Rooms successfully created and mapped to dept_ci_001.")

        print("\n--- Step 2: Align Sections B, C, D, E in Timetable Slots ---")
        
        # Room and Section mapping
        alignments = [
            ("CSE-AIML-B_2026", "room_4211"),
            ("CSE-AIML-C_2026", "room_4213"),
            ("CSE-AIML-D_2026", "room_4214"),
            ("CSE-AIML-E_2026", "room_4215"),
        ]

        for section_id, room_id in alignments:
            # Clear old slots for this section to prevent duplicates
            await conn.execute(
                text(f"DELETE FROM timetable_slots WHERE section_id = '{section_id}';")
            )
            
            # Clone from CSE-AIML-A_2026, replacing section_id and room_id
            await conn.execute(
                text(f"""
                    INSERT INTO timetable_slots (course_code, faculty_id, section_id, room_id, slot_type, day_of_week, start_time, end_time, created_at, updated_at)
                    SELECT course_code, faculty_id, '{section_id}', '{room_id}', slot_type, day_of_week, start_time, end_time, NOW(), NOW()
                    FROM timetable_slots
                    WHERE section_id = 'CSE-AIML-A_2026';
                """)
            )
            print(f"✅ Cloned timetable slots for {section_id} into room {room_id}")

    print("\n🎉 Seeding and room alignment complete!")
    await engine.dispose()

if __name__ == "__main__":
    asyncio.run(main())
