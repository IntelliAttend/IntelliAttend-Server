import asyncio
import os
import random
import sys
from datetime import datetime, timedelta

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def populate_mobile_requirements():
    print("🚀 Starting Mobile Requirements Population...")

    # 1. FACULTY STATS
    print("📈 Populating 'faculty_stats'...")
    faculties = ["FAC01", "FAC02", "FAC03"]
    for fid in faculties:
        # Generate some mock history
        history = []
        for i in range(7):
            date = (datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d")
            history.append({"date": date, "count": random.randint(30, 55)})

        await db.collection("faculty_stats").document(fid).set(
            {
                "faculty_id": fid,
                "live_present_count": 0,
                "total_expected_strength": 60,
                "attendance_history": history,
                "department_average": 82.5,
                "updated_at": datetime.utcnow(),
            },
            merge=True,
        )
    print("✅ 'faculty_stats' initialized.")

    # 2. COURSES (from subjects)
    print("📚 Populating 'courses' from 'subjects'...")
    async for sub_doc in db.collection("subjects").stream():
        s_data = sub_doc.to_dict()
        course_id = sub_doc.id

        # Link to FAC03 for testing
        await db.collection("subjects").document(course_id).set(
            {
                "course_code": s_data.get("subject_code"),
                "course_name": s_data.get("subject_name"),
                "faculty_email": "fac03@mrcet.ac.in",  # Link to our test faculty
                "total_students": random.randint(50, 70),
                "materials_count": random.randint(5, 15),
                "syllabus_progress": 0.45,
                "department_id": s_data.get("department_id"),
                "updated_at": datetime.utcnow(),
            },
            merge=True,
        )
    print("✅ 'courses' initialized.")

    # 3. COURSE ENROLLMENTS
    print("👥 Populating 'course_enrollments'...")
    # For simplicity, let's enroll some students from SEC_CSE_A into 'BDA' (Big Data)
    students_to_enroll = ["23N31A6601", "23N31A6602", "23N31A6603"]
    course_id = "BDA"

    for sid in students_to_enroll:
        # Fetch student name
        s_doc = await db.collection("students").document(sid).get()
        s_name = s_doc.to_dict().get("name") if s_doc.exists else "Unknown"

        await db.collection("course_enrollments").document(course_id).collection(
            "students"
        ).document(sid).set(
            {
                "student_name": s_name,
                "roll_number": sid,
                "attendance_percentage": random.uniform(65.0, 95.0),
                "last_seen": datetime.utcnow() - timedelta(days=random.randint(0, 2)),
                "status": "active",
            },
            merge=True,
        )
    print("✅ 'course_enrollments' initialized.")

    print("\n✨ ALL MOBILE DATA REQUIREMENTS POPULATED!")


if __name__ == "__main__":
    asyncio.run(populate_mobile_requirements())
