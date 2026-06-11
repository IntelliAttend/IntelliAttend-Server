import asyncio
import os
import random
import sys
from datetime import datetime, timedelta

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import SERVER_TIMESTAMP, db


async def hydrate_database():
    print("🌊 Starting Full System Hydration for FAC03...")
    fac_id = "FAC03"
    fac_email = "fac03@mrcet.ac.in"

    # 1. FACULTY PROFILE
    print("👤 Hydrating 'faculties'...")
    await db.collection("faculties").document(fac_id).set(
        {
            "name": "DR GURUNADHAM",
            "department": "Computer Science & Engineering",
            "designation": "Professor & Head",
            "device_id": "df4d6b584916c82b",
            "account_status": "ACTIVE",
            "is_registered": True,
            "email": fac_email,
        },
        merge=True,
    )

    # 2. ANALYTICS HUB
    print("📈 Hydrating 'faculty_stats'...")
    history = []
    for i in range(14):  # 2 weeks of data
        date = (datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d")
        history.append({"date": date, "count": random.randint(45, 58)})

    await db.collection("faculty_stats").document(fac_id).set(
        {
            "live_present_count": 52,
            "total_expected_strength": 60,
            "attendance_history": history,
            "department_average": 84.2,
            "faculty_id": fac_id,
            "updated_at": SERVER_TIMESTAMP,
        },
        merge=True,
    )

    # 3. COURSE MANAGEMENT
    print("📚 Hydrating 'courses'...")
    courses = [
        {"id": "BDA", "code": "CS301", "name": "Big Data Analytics", "progress": 0.75},
        {"id": "ML", "code": "CS302", "name": "Machine Learning", "progress": 0.45},
    ]
    for c in courses:
        await db.collection("courses").document(c["id"]).set(
            {
                "course_code": c["code"],
                "course_name": c["name"],
                "faculty_email": fac_email,
                "total_students": 60,
                "materials_count": random.randint(8, 20),
                "syllabus_progress": c["progress"],
                "updated_at": SERVER_TIMESTAMP,
            },
            merge=True,
        )

    # 4. STUDENT DIRECTORY & REPORTS
    print("👥 Hydrating 'course_enrollments'...")
    students = [
        {"id": "23N31A6601", "name": "A SNEHITHA", "pct": 88.5},
        {"id": "23N31A6602", "name": "B RAHUL", "pct": 72.0},  # Defaulter
        {"id": "23N31A6603", "name": "C MOUNIKA", "pct": 94.2},
    ]
    for s in students:
        await db.collection("course_enrollments").document("BDA").collection("students").document(
            s["id"]
        ).set(
            {
                "student_name": s["name"],
                "roll_number": s["id"],
                "attendance_percentage": s["pct"],
                "last_seen": datetime.now() - timedelta(hours=random.randint(1, 24)),
                "status": "active",
            },
            merge=True,
        )

    # 5. REAL-TIME LIVE MONITOR (Mock Active Session)
    print("⚡ Hydrating 'active_sessions' for Live Monitor test...")
    session_id = "MOCK_SESSION_SAT"
    await db.collection("active_sessions").document(session_id).set(
        {
            "faculty_email": fac_email,
            "status": "active",
            "present_count": 2,
            "course_id": "BDA",
            "room_id": "ROOM_301",
            "start_time": SERVER_TIMESTAMP,
        },
        merge=True,
    )

    # Add 2 attendees to the mock session
    attendees = [
        {"id": "23N31A6601", "name": "A SNEHITHA"},
        {"id": "23N31A6603", "name": "C MOUNIKA"},
    ]
    for a in attendees:
        await db.collection("active_sessions").document(session_id).collection(
            "attendees"
        ).document(a["id"]).set(
            {
                "status": "present",
                "studentName": a["name"],
                "student_id": a["id"],
                "device_id": f"device_{a['id']}",
                "timestamp": SERVER_TIMESTAMP,
            },
            merge=True,
        )

    print("\n✅ SYSTEM HYDRATION COMPLETE!")
    print(f"👉 Profile: faculties/{fac_id}")
    print(f"👉 Active Session: active_sessions/{session_id}")


if __name__ == "__main__":
    asyncio.run(hydrate_database())
