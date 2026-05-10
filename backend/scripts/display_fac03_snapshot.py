import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())

from google.cloud.firestore import FieldFilter

from app.core.firebase import db


async def display_all_data():
    fac_id = "FAC03"
    fac_email = "fac03@mrcet.ac.in"

    print(f"📡 FULL DATABASE SNAPSHOT FOR: {fac_id}")
    print("=" * 60)

    # 1. AUTH RECORD (users)
    print("\n[1] AUTHENTICATION RECORD (Collection: users)")
    u_doc = await db.collection("users").document(fac_id).get()
    if u_doc.exists:
        for k, v in u_doc.to_dict().items():
            print(f"    {k}: {v}")
    else:
        print("    ❌ Record not found in 'users'")

    # 2. FACULTY PROFILE (faculties)
    print("\n[2] FACULTY PROFILE (Collection: faculties)")
    f_doc = await db.collection("faculties").document(fac_id).get()
    if f_doc.exists:
        for k, v in f_doc.to_dict().items():
            print(f"    {k}: {v}")
    else:
        print("    ❌ Record not found in 'faculties'")

    # 3. TIMETABLE
    print("\n[3] TIMETABLE (Collection: timetables)")
    t_query = (
        db.collection("timetable_slots").where(filter=FieldFilter("faculty_id", "==", fac_id)).stream()
    )
    count = 0
    async for doc in t_query:
        d = doc.to_dict()
        print(
            f"    📅 {d.get('subject_name')} ({d.get('subject_code')}) | {d.get('start_time')} | Day: {d.get('day_of_week')}"
        )
        count += 1
    if count == 0:
        print("    ❌ No timetable entries found")

    # 4. ANALYTICS HUB
    print("\n[4] ANALYTICS HUB (Collection: faculty_stats)")
    s_doc = await db.collection("faculty_stats").document(fac_id).get()
    if s_doc.exists:
        d = s_doc.to_dict()
        print(f"    Live Count: {d.get('live_present_count')}")
        print(f"    Expected: {d.get('total_expected_strength')}")
        print(f"    Dept Avg: {d.get('department_average')}%")
        print(f"    History: {len(d.get('attendance_history', []))} days recorded")
    else:
        print("    ❌ Stats record not found")

    # 5. COURSES
    print("\n[5] COURSES (Collection: courses)")
    c_query = (
        db.collection("subjects")
        .where(filter=FieldFilter("faculty_email", "==", fac_email))
        .stream()
    )
    count = 0
    async for doc in c_query:
        d = doc.to_dict()
        print(
            f"    📚 {d.get('course_name')} ({d.get('course_code')}) | Progress: {d.get('syllabus_progress')*100}% | Students: {d.get('total_students')}"
        )
        count += 1
    if count == 0:
        print("    ❌ No courses linked to this email")

    # 6. ACTIVE SESSIONS
    print("\n[6] ACTIVE SESSIONS (Collection: active_sessions)")
    as_query = (
        db.collection("ActiveSessions")
        .where(filter=FieldFilter("faculty_email", "==", fac_email))
        .stream()
    )
    async for doc in as_query:
        d = doc.to_dict()
        print(
            f"    ⚡ Session ID: {doc.id} | Status: {d.get('status')} | Present: {d.get('present_count')}"
        )
        # Peek at attendees
        att_query = (
            db.collection("ActiveSessions")
            .document(doc.id)
            .collection("Attendance")
            .limit(3)
            .stream()
        )
        async for att in att_query:
            ad = att.to_dict()
            print(
                f"       ✅ Attended: {ad.get('studentName')} ({att.id}) at {ad.get('timestamp')}"
            )

    print("\n" + "=" * 60)
    print("✨ END OF DATA SNAPSHOT")


if __name__ == "__main__":
    asyncio.run(display_all_data())
