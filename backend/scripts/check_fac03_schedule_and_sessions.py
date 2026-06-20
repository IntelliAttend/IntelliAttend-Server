"""
Script to fetch schedule and active sessions for fac03@mrcet.ac.in
"""
import asyncio
from datetime import datetime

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
    )

    query2 = (
    )

    slot_docs = []
    seen_ids = set()

        if doc.id not in seen_ids:
            slot_docs.append(doc)

        if doc.id not in seen_ids:
            slot_docs.append(doc)

    if not slot_docs:
        print("No classes scheduled for today.")
    else:
            data = doc.to_dict()
            subject_data = subject_doc.to_dict() if subject_doc.exists else {}
            
            classroom_data = classroom_doc.to_dict() if classroom_doc.exists else {}
            
            section_data = section_doc.to_dict() if section_doc.exists else {}

            
            if current_time > end:
                status = "completed"
            elif current_time >= start:
                status = "current"
            else:
                status = "upcoming"

            print(f"  Time: {start} - {end}")
            print(f"  Status: {status.upper()}")
            print(f"  Can Start Session: {status != 'completed' and status == 'current'}")
            print("-" * 60)

    # 2. Query active sessions for this faculty
    print(f"\n🔴 ACTIVE SESSIONS:")
    print("-" * 60)

    active_sessions_query = (
    )

    active_sessions = []
        active_sessions.append(doc)

    # Also check sessions collection
    sessions_query = (
    )

    sessions = []
        sessions.append(doc)

    if not active_sessions and not sessions:
        print("No active sessions found.")
    else:
        for doc in active_sessions:
            data = doc.to_dict()
            print(f"  Session ID: {doc.id}")
            print("-" * 60)

        for doc in sessions:
            data = doc.to_dict()
            print(f"  Session ID (sessions): {doc.id}")
            print("-" * 60)

    print(f"\n✅ Query complete.")

if __name__ == "__main__":
    asyncio.run(main())
