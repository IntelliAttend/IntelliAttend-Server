import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def check_firebase_data():
    email = "fac99@mrcet.ac.in"
    print(f"🔍 Checking Firebase data for {email}...")

    # Check users collection
    user_ref = db.collection("users").document(email)
    user_doc = await user_ref.get()
    
    if user_doc.exists:
        data = user_doc.to_dict()
        print(f"👤 User Doc found.")
        print(f"   Firebase UID: {data.get('firebase_uid', '❌ MISSING')}")
        print(f"   Employee ID: {data.get('employee_id')}")
    else:
        print(f"❌ User document for {email} not found.")

if __name__ == "__main__":
    asyncio.run(check_firebase_data())
