"""
Comprehensive Test Seed Script — Creates everything needed for a live QR workflow test.

Run from the IntelliAttend-Server root:
    cd "/Users/balaseetharamanjaneyulu/Dev/IntelliAttend /IntelliAttend-Server"
    PYTHONPATH="./backend:$PYTHONPATH" backend/venv/bin/python scripts/seed_test_data.py
"""
import asyncio
import os
import sys
from datetime import datetime

sys.path.append(os.path.join(os.getcwd(), "backend"))

from app.core.firebase import db
import firebase_admin
from firebase_admin import auth

# ── Constants ────────────────────────────────────────────────────────────────
TODAY = datetime.now().strftime("%A")  # e.g. "Sunday"
FACULTY_EMAIL = "faculty@mrcet.ac.in"
FACULTY_PASSWORD = "Test1234!"
FACULTY_NAME = "Prof. John"
FACULTY_PHONE = "+919876543210"

STUDENTS = [
    {"roll": "23N31A6601", "name": "Alice Reddy",   "email": "23n31a6601@mrcet.ac.in", "password": "Test1234!", "section": "A", "dept": "CSE"},
    {"roll": "23N31A6602", "name": "Bob Kumar",     "email": "23n31a6602@mrcet.ac.in", "password": "Test1234!", "section": "A", "dept": "CSE"},
    {"roll": "23N31A6603", "name": "Charlie Rao",    "email": "23n31a6603@mrcet.ac.in", "password": "Test1234!", "section": "A", "dept": "CSE"},
]

ROOM_ID = "CI-301"
ROOM_GPS = {"lat": 17.5956, "lng": 78.4123}

# ── Seeding Functions ────────────────────────────────────────────────────────

async def seed_today_timetable():
    """Create a timetable slot for TODAY so the Faculty app sees a class."""
    print(f"\n📅 Seeding timetable slot for TODAY ({TODAY})...")
    slots = [
        {
            "subject_name": "Mobile Computing",
            "subject_code": "CSE-301",
            "room_number": ROOM_ID,
            "start_time": "09:00 AM",
            "end_time": "10:00 AM",
            "day_of_week": TODAY,
            "faculty_emails": [FACULTY_EMAIL],
            "section": "A",
            "department": "CSE",
        },
    ]
    collection = db.collection("timetable_slots")
    for slot in slots:
        doc_ref = collection.document()
        await doc_ref.set(slot)
        print(f"  ✅ {slot['subject_name']} — {TODAY} {slot['start_time']} → {slot['end_time']}")


async def seed_rooms():
    """Ensure rooms exist with GPS coordinates."""
    print("\n🏢 Seeding rooms with GPS...")
    rooms = [
        {"id": "CI-301", "room_name": "Computer Lab 1", "building": "Central IT", "floor": "3rd Floor",
         "gps_coords": {"lat": 17.5956, "lng": 78.4123, "radius": 50}},
        {"id": "CI-302", "room_name": "Seminar Hall A", "building": "Central IT", "floor": "3rd Floor",
         "gps_coords": {"lat": 17.5958, "lng": 78.4125, "radius": 30}},
    ]
    for room in rooms:
        rid = room.pop("id")
        await db.collection("rooms").document(rid).set(room)
        print(f"  ✅ {rid} — {room['room_name']} (GPS: {room['gps_coords']['lat']}, {room['gps_coords']['lng']}, r={room['gps_coords']['radius']}m)")


async def seed_faculty_auth():
    """Create faculty Firebase Auth account + users collection entry."""
    print(f"\n👨‍🏫 Seeding faculty auth account: {FACULTY_EMAIL}")
    try:
        user = auth.get_user_by_email(FACULTY_EMAIL)
        print(f"  ⏭️  Already exists (UID: {user.uid})")
    except auth.UserNotFoundError:
        user = auth.create_user(
            email=FACULTY_EMAIL,
            password=FACULTY_PASSWORD,
            display_name=FACULTY_NAME,
            phone_number=FACULTY_PHONE,
        )
        print(f"  ✅ Created — UID: {user.uid}")

    # Write to `users` collection (used by RBAC)
    await db.collection("users").document(FACULTY_EMAIL).set({
        "email": FACULTY_EMAIL,
        "name": FACULTY_NAME,
        "role": "faculty",
        "department_id": "CSE",
        "phone": FACULTY_PHONE,
        "status": "active",
    })
    print(f"  ✅ Written to users/{FACULTY_EMAIL}")


async def seed_student_auth():
    """Create student Firebase Auth accounts + users + students collections."""
    print("\n🎓 Seeding student auth accounts...")
    for s in STUDENTS:
        try:
            user = auth.get_user_by_email(s["email"])
            print(f"  ⏭️  {s['roll']} already exists (UID: {user.uid})")
        except auth.UserNotFoundError:
            user = auth.create_user(
                email=s["email"],
                password=s["password"],
                display_name=s["name"],
            )
            print(f"  ✅ {s['roll']} ({s['name']}) — UID: {user.uid}")

        # Write to `users` collection
        await db.collection("users").document(s["email"]).set({
            "email": s["email"],
            "name": s["name"],
            "role": "student",
            "student_id": s["roll"],
            "section_id": s["section"],
            "department_id": s["dept"],
            "status": "active",
        })

        # Write to `students` collection
        await db.collection("students").document(s["roll"]).set({
            "roll_number": s["roll"],
            "full_name": s["name"],
            "email": s["email"],
            "section_id": s["section"],
            "department_id": s["dept"],
            "attendance_percentage": 82.5,
            "status": "active",
        })
        print(f"  ✅ Written to users/ + students/{s['roll']}")


# ── Main ─────────────────────────────────────────────────────────────────────

async def main():
    print("=" * 60)
    print("  IntelliAttend — Test Data Seed (QR Workflow)")
    print("=" * 60)
    print(f"  Date: {datetime.now().strftime('%A %d %B %Y')}")
    print(f"  Project: intelliattend-a2564")
    print("=" * 60)

    await seed_today_timetable()
    await seed_rooms()
    await seed_faculty_auth()
    await seed_student_auth()

    print("\n" + "=" * 60)
    print("  ✨ SEEDING COMPLETE — Ready for QR Workflow Test")
    print("=" * 60)
    print()
    print("  🔑 FACULTY LOGIN:")
    print(f"     Email:    {FACULTY_EMAIL}")
    print(f"     Password: {FACULTY_PASSWORD}")
    print()
    print("  🔑 STUDENT LOGINS:")
    for s in STUDENTS:
        print(f"     {s['roll']} ({s['name']})")
        print(f"       Email:    {s['email']}")
        print(f"       Password: {s['password']}")
    print()
    print("  📅 TODAY'S CLASS:")
    print(f"     Subject:    Mobile Computing (CSE-301)")
    print(f"     Room:       {ROOM_ID} (Computer Lab 1)")
    print(f"     GPS:        {ROOM_GPS['lat']}, {ROOM_GPS['lng']}")
    print(f"     Time:       09:00 AM – 10:00 AM")
    print(f"     Section:    A")
    print()
    print("  🔄 TEST FLOW:")
    print(f"     1. Faculty App  → Login → Start Session → Get OTP")
    print(f"     2. SmartBoard   → Enter OTP → QR rotation starts")
    print(f"     3. Student App  → Scan QR → Biometric → GPS → Submit")
    print(f"     4. Server       → HMAC + GPS + Trust Engine → PRESENT/REJECTED")
    print()


if __name__ == "__main__":
    asyncio.run(main())
