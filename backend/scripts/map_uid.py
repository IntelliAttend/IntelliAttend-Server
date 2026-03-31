import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def map_uid():
    email = "fac99@mrcet.ac.in"
    uid = "NWSIyS4tIKRmAC3NWm8UecjnJaY2"
    
    print(f"🔗 Mapping UID {uid} to {email}...")

    # 1. Update 'users'
    user_ref = db.collection("users").document(email)
    await user_ref.update({"firebase_uid": uid})
    print("✅ Updated 'users' collection.")

    # 2. Update 'faculties'
    faculty_ref = db.collection("faculties").document(email)
    await faculty_ref.update({"firebase_uid": uid})
    print("✅ Updated 'faculties' collection.")

if __name__ == "__main__":
    asyncio.run(map_uid())
