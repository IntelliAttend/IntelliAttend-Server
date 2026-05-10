import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def data_integrity_fix():
    print("🛠️ Starting Data Integrity Fix for Email-Centric Queries...")

    # 1. Update 'timetables'
    print("📅 Updating 'timetables' with 'faculty_email'...")
    async for doc in db.collection("timetable_slots").stream():
        d = doc.to_dict()
        faculty_id = d.get("faculty_id")
        if faculty_id:
            # Derived email (e.g. FAC03 -> fac03@mrcet.ac.in)
            email = f"{faculty_id.lower()}@mrcet.ac.in"
            await doc.reference.update({"faculty_email": email})
            print(f"   ✅ Updated {doc.id} with email {email}")

    # 2. Update 'faculties' profile to include 'email' field
    print("👤 Updating 'faculties' profile with 'email' field...")
    async for doc in db.collection("faculties").stream():
        # Document ID is the identifier (e.g. FAC03)
        email = f"{doc.id.lower()}@mrcet.ac.in"
        await doc.reference.update({"email": email})
        print(f"   ✅ Updated faculty {doc.id} with email {email}")

    print("\n✨ DATA INTEGRITY FIX COMPLETE!")


if __name__ == "__main__":
    asyncio.run(data_integrity_fix())
