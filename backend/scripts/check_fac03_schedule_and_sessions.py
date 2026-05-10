"""
Script to fetch schedule and active sessions for fac03@mrcet.ac.in
"""
import asyncio
from datetime import datetime
from google.cloud.firestore import FieldFilter
from app.core.firebase import db

async def main():
    faculty_email = "fac03@mrcet.ac.in"
    today = datetime.now()
    day_name = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"][today.weekday()]
    current_time = today.strftime("%H:%M")
    date_str = today.strftime("%Y-%m-%d")

    print(f"=" * 60)
    print(f"Faculty: {faculty_email}")
    print(f"Date: {date_str} ({day_name})")
    print(f"Current Time: {current_time}")
    print(f"=" * 60)

    # 1. Query timetable slots for this faculty
    print(f"\n📅 TODAY'S SCHEDULE:")
    print("-" * 60)

    query1 = (
        db.collection("timetable_slots")
        .where(filter=FieldFilter("faculty_emails", "array_contains", faculty_email))
        .where(filter=FieldFilter("day_of_week", "==", day_name))
    )

    query2 = (
        db.collection("timetable_slots")
        .where(filter=FieldFilter("faculty_id", "==", faculty_email))
        .where(filter=FieldFilter("day_of_week", "==", day_name))
    )

    slot_docs = []
    seen_ids = set()

    async for doc in query1.stream():
        if doc.id not in seen_ids:
            slot_docs.append(doc)
            seen_ids.add(doc.id)

    async for doc in query2.stream():
        if doc.id not in seen_ids:
            slot_docs.append(doc)
            seen_ids.add(doc.id)

    if not slot_docs:
        print("No classes scheduled for today.")
    else:
        for doc in sorted(slot_docs, key=lambda d: d.to_dict().get("start_time", "")):
            data = doc.to_dict()
            subject_doc = await db.collection("subjects").document(data["subject_id"]).get()
            subject_data = subject_doc.to_dict() if subject_doc.exists else {}
            
            classroom_doc = await db.collection("classrooms").document(data["classroom_id"]).get()
            classroom_data = classroom_doc.to_dict() if classroom_doc.exists else {}
            
            section_doc = await db.collection("sections").document(data["section_id"]).get()
            section_data = section_doc.to_dict() if section_doc.exists else {}

            start = data.get("start_time", "")
            end = data.get("end_time", "")
            
            if current_time > end:
                status = "completed"
            elif current_time >= start:
                status = "current"
            else:
                status = "upcoming"

            print(f"  Slot: {data.get('slot_number', 'N/A')}")
            print(f"  Subject: {subject_data.get('subject_name', subject_data.get('name', 'Unknown'))} ({subject_data.get('subject_code', subject_data.get('code', ''))})")
            print(f"  Section: {section_data.get('section_name', 'Unknown')}")
            print(f"  Room: {classroom_data.get('room_number', 'Unknown')}")
            print(f"  Time: {start} - {end}")
            print(f"  Status: {status.upper()}")
            print(f"  Can Start Session: {status != 'completed' and status == 'current'}")
            print("-" * 60)

    # 2. Query active sessions for this faculty
    print(f"\n🔴 ACTIVE SESSIONS:")
    print("-" * 60)

    active_sessions_query = (
        db.collection("ActiveSessions")
        .where(filter=FieldFilter("faculty_id", "==", faculty_email))
        .where(filter=FieldFilter("status", "==", "active"))
    )

    active_sessions = []
    async for doc in active_sessions_query.stream():
        active_sessions.append(doc)

    # Also check sessions collection
    sessions_query = (
        db.collection("sessions")
        .where(filter=FieldFilter("faculty_id", "==", faculty_email))
        .where(filter=FieldFilter("status", "==", "active"))
    )

    sessions = []
    async for doc in sessions_query.stream():
        sessions.append(doc)

    if not active_sessions and not sessions:
        print("No active sessions found.")
    else:
        for doc in active_sessions:
            data = doc.to_dict()
            print(f"  Session ID: {doc.id}")
            print(f"  Subject: {data.get('subject_name', 'Unknown')}")
            print(f"  Section/Class: {data.get('section_id', data.get('class_id', 'Unknown'))}")
            print(f"  Room: {data.get('room_id', 'Unknown')}")
            print(f"  Present Count: {data.get('present_count', 0)}/{data.get('expected_count', 0)}")
            print(f"  Token Sequence: {data.get('rotation_sequence', 0)}")
            print(f"  Created At: {data.get('created_at', 'Unknown')}")
            print("-" * 60)

        for doc in sessions:
            data = doc.to_dict()
            print(f"  Session ID (sessions): {doc.id}")
            print(f"  Slot ID: {data.get('slot_id', 'N/A')}")
            print(f"  Status: {data.get('status', 'Unknown')}")
            print(f"  Created At: {data.get('created_at', 'Unknown')}")
            print("-" * 60)

    print(f"\n✅ Query complete.")

if __name__ == "__main__":
    asyncio.run(main())
