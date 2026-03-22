import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def get_otp():
    student_id = "23n31a6645"
    print(f"🔍 Searching for OTP for: {student_id}")
    
    # 1. Check unified OTP collection
    otp_id = f"{student_id}_registration"
    otp_doc = await db.collection("otps").document(otp_id).get()
    
    if otp_doc.exists:
        data = otp_doc.to_dict()
        print(f"✅ UNIFIED OTP: {data.get('otp')}")
        return

    # 2. Check student document (alternative storage)
    student_doc = await db.collection("students").document(student_id).get()
    if student_doc.exists:
        data = student_doc.to_dict()
        otp = data.get("registration_otp")
        if otp:
            print(f"✅ STUDENT RECORD OTP: {otp}")
            return
            
    print("❌ No active registration OTP found. Please ensure you clicked 'Register' in the app first.")

if __name__ == "__main__":
    asyncio.run(get_otp())
