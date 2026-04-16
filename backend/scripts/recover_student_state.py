import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def recover_student():
    student_id = "23n31a6645"
    print(f"🔧 Recovering broken registration state for: {student_id}")

    # 1. Ensure user document exists
    user_ref = db.collection("users").document(student_id)
    await user_ref.set(
        {
            "id": student_id,
            "email": f"{student_id}@mrcet.ac.in",
            "role": "student",
            "account_status": "PENDING_REGISTRATION",
            "pin_verified_at": datetime.utcnow(),  # Grant access to step 3
        },
        merge=True,
    )

    print(f"✅ User document created and PIN marked as VERIFIED for {student_id}.")
    print("🚀 Student can now proceed directly to 'Step 3: Complete Registration' in the app.")


if __name__ == "__main__":
    asyncio.run(recover_student())
