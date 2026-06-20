import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())



async def get_otp():
    student_id = "23n31a6645"
    print(f"🔍 Searching for OTP for: {student_id}")

    # 1. Check unified OTP collection
    otp_id = f"{student_id}_registration"

    if otp_doc.exists:
        data = otp_doc.to_dict()
        return

    # 2. Check student document (alternative storage)
    if student_doc.exists:
        data = student_doc.to_dict()
        if otp:
            print(f"✅ STUDENT RECORD OTP: {otp}")
            return

    print(
        "❌ No active registration OTP found. Please ensure you clicked 'Register' in the app first."
    )


if __name__ == "__main__":
    asyncio.run(get_otp())
