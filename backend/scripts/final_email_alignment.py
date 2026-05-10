import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def final_email_lockdown():
    print("🔒 Starting Final Email-Only Alignment...")

    # 1. Update 'faculties' - Add faculty_email field
    print("👤 Aligning 'faculties'...")
    async for doc in db.collection("faculties").stream():
        d = doc.to_dict()
        email = d.get("email") or f"{doc.id.lower()}@mrcet.ac.in"
        await doc.reference.update({"faculty_email": email})
        print(f"   ✅ Updated faculties/{doc.id} with faculty_email: {email}")

    # 2. Update 'faculty_stats' - Add faculty_email field
    print("📈 Aligning 'faculty_stats'...")
    async for doc in db.collection("faculty_stats").stream():
        d = doc.to_dict()
        faculty_id = d.get("faculty_id") or doc.id
        email = f"{faculty_id.lower()}@mrcet.ac.in"
        await doc.reference.update({"faculty_email": email})
        print(f"   ✅ Updated faculty_stats/{doc.id} with faculty_email: {email}")

    # 3. Verify 'timetables'
    print("📅 Verifying 'timetables'...")
    async for doc in db.collection("timetable_slots").stream():
        d = doc.to_dict()
        if "faculty_email" not in d:
            faculty_id = d.get("faculty_id")
            email = f"{faculty_id.lower()}@mrcet.ac.in"
            await doc.reference.update({"faculty_email": email})
            print(f"   ✅ Fixed missing email in timetables/{doc.id}")

    print("\n✨ FINAL ALIGNMENT COMPLETE!")


if __name__ == "__main__":
    asyncio.run(final_email_lockdown())
