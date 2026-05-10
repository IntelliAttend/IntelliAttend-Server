import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def reset_specific_faculty(target_id: str):
    print(f"🧹 TARGETING SPECIFIC FACULTY: {target_id}")
    print("=" * 50)

    try:
        # 1. Verify existence in 'faculty' collection
        fac_ref = db.collection("faculties").document(target_id)
        fac_doc = await fac_ref.get()

        if not fac_doc.exists:
            print(f"❌ Error: {target_id} not found in 'faculty' collection.")
            # Let's check if it exists in 'users' at least
            user_check = await db.collection("users").document(target_id).get()
            if not user_check.exists:
                return

        # 2. Reset payload
        reset_payload = {
            "account_status": "PENDING_REGISTRATION",
            "device_id": None,
            "device_fingerprint": None,
            "device_brand": None,
            "device_manufacturer": None,
            "device_model": None,
            "is_registered": False,
            "password_hash": None,
            "pin_verified_at": None,
            "updated_at": datetime.utcnow(),
        }

        # 3. Apply reset to 'users' collection
        await db.collection("users").document(target_id).set(reset_payload, merge=True)
        print(f"✅ Cleaned 'users' record for {target_id}")

        # 4. Apply reset to 'faculty' collection
        await db.collection("faculties").document(target_id).set(reset_payload, merge=True)
        print(f"✅ Cleaned 'faculty' profile for {target_id}")

        # 5. Clear any old OTPs or attendance records for this test
        attendance_query = (
            db.collection("faculty_attendance").where("faculty_id", "==", target_id).stream()
        )
        async for doc in attendance_query:
            await doc.reference.delete()
        print("✅ Wiped historical attendance records.")

        print(f"\n✨ SUCCESS: {target_id} is now a blank slate.")
        print(f"📱 Mobile Team can now use {target_id} for /register/initiate.")

    except Exception as e:
        print(f"💥 Error: {str(e)}")


if __name__ == "__main__":
    # Target FAC03 specifically as requested
    asyncio.run(reset_specific_faculty("FAC03"))
