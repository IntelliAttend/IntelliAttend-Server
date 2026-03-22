import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def inspect_failure():
    student_id = "23n31a6645"
    print(f"🔍 Inspecting state for: {student_id}")
    
    # 1. Check Student Doc
    student_doc = await db.collection("students").document(student_id).get()
    if student_doc.exists:
        data = student_doc.to_dict()
        print(f"\n📄 Student Document:")
        print(f"   - account_status: {data.get('account_status')}")
        print(f"   - pin_verified_at: {data.get('pin_verified_at')}")
        print(f"   - otp_verified: {data.get('otp_verified')}")
        print(f"   - is_registered: {data.get('is_registered')}")
    else:
        print("❌ Student document NOT found in 'students' collection.")

    # 2. Check User Doc
    user_doc = await db.collection("users").document(student_id).get()
    if user_doc.exists:
        data = user_doc.to_dict()
        print(f"\n👤 User Document:")
        print(f"   - account_status: {data.get('account_status')}")
        print(f"   - pin_verified_at: {data.get('pin_verified_at')}")
    else:
        print("❌ User document NOT found in 'users' collection.")

    # 3. Check Audit Logs
    print("\n📜 Recent Audit Logs for this ID:")
    audit_logs = db.collection("security_audit_log")\
        .where("actor_id", "==", student_id)\
        .order_by("timestamp", direction="DESCENDING")\
        .limit(5).stream()
    
    async for log in audit_logs:
        l = log.to_dict()
        print(f"   - [{l.get('timestamp')}] {l.get('action_type')}: {l.get('details')}")

if __name__ == "__main__":
    asyncio.run(inspect_failure())
