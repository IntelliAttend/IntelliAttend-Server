import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())



async def find_and_reset():
    print("🔍 Searching for a real faculty member to reset...")

    # 1. List first few faculty members
    faculties = []
    async for doc in fac_ref:
        faculties.append(doc.id)

    if not faculties:
        print("❌ No faculty members found in the database!")
        return

    # Let's pick the first one (e.g., FAC03 or similar)
    target_id = faculties[0]
    print(f"🎯 Target found: {target_id}. Resetting registration data...")

    # 2. Reset in 'users' collection

    reset_payload = {
        "account_status": "PENDING_REGISTRATION",
        "device_id": None,
        "device_fingerprint": None,
        "device_brand": None,
        "device_model": None,
        "is_registered": False,
        "password_hash": None,
        "pin_verified_at": None,
    }

    print(f"✅ Reset 'users' record for {target_id}")

    # 3. Reset in 'faculty' collection
    print(f"✅ Reset 'faculty' record for {target_id}")

    print(f"\n🚀 READY! You can now use ID: {target_id} for your mobile registration test.")


if __name__ == "__main__":
    asyncio.run(find_and_reset())
