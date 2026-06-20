import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())




async def display_all_data():
    fac_id = "FAC03"
    fac_email = "fac03@mrcet.ac.in"

    print(f"📡 FULL DATABASE SNAPSHOT FOR: {fac_id}")
    print("=" * 60)

    # 1. AUTH RECORD (users)
    print("\n[1] AUTHENTICATION RECORD (Collection: users)")
    if u_doc.exists:
        for k, v in u_doc.to_dict().items():
            print(f"    {k}: {v}")
    else:
        print("    ❌ Record not found in 'users'")

    # 2. FACULTY PROFILE (faculties)
    print("\n[2] FACULTY PROFILE (Collection: faculties)")
    if f_doc.exists:
        for k, v in f_doc.to_dict().items():
            print(f"    {k}: {v}")
    else:
        print("    ❌ Record not found in 'faculties'")

    # 3. TIMETABLE
    print("\n[3] TIMETABLE (Collection: timetables)")
    t_query = (
    )
    count = 0
    async for doc in t_query:
        d = doc.to_dict()
        print(
        )
        count += 1
    if count == 0:
        print("    ❌ No timetable entries found")

    # 4. ANALYTICS HUB
    print("\n[4] ANALYTICS HUB (Collection: faculty_stats)")
    if s_doc.exists:
        d = s_doc.to_dict()
    else:
        print("    ❌ Stats record not found")

    # 5. COURSES
    print("\n[5] COURSES (Collection: courses)")
    c_query = (
    )
    count = 0
    async for doc in c_query:
        d = doc.to_dict()
        print(
        )
        count += 1
    if count == 0:
        print("    ❌ No courses linked to this email")

    # 6. ACTIVE SESSIONS
    print("\n[6] ACTIVE SESSIONS (Collection: active_sessions)")
    as_query = (
    )
    async for doc in as_query:
        d = doc.to_dict()
        print(
        )
        # Peek at attendees
        att_query = (
        )
        async for att in att_query:
            ad = att.to_dict()
            print(
            )

    print("\n" + "=" * 60)
    print("✨ END OF DATA SNAPSHOT")


if __name__ == "__main__":
    asyncio.run(display_all_data())
