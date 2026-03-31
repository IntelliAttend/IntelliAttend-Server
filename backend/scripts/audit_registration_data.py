import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from google.cloud.firestore import FieldFilter
from app.core.firebase import db

async def audit_data():
    student_id = "23n31a6645"
    print(f"📊 FULL DATA AUDIT: Student {student_id}")
    print("=" * 60)

    # 1. Inspect the 'users' collection (Unified Auth Profile)
    user_ref = db.collection("users").document(student_id)
    user_doc = await user_ref.get()
    
    if user_doc.exists:
        print("\n📂 DATABASE COLLECTION: 'users'")
        data = user_doc.to_dict()
        for k, v in data.items():
            if k == "password_hash":
                print(f"   - {k}: [SECURE HASH] {v[:20]}...") 
            else:
                print(f"   - {k}: {v}")
    else:
        print("\n❌ No record found in 'users' collection.")

    # 2. Inspect the 'students' collection (Hardware & Profile)
    student_ref = db.collection("students").document(student_id)
    student_doc = await student_ref.get()
    
    if student_doc.exists:
        print("\n📂 DATABASE COLLECTION: 'students'")
        data = student_doc.to_dict()
        for k, v in data.items():
            if k == "password_hash":
                continue # Skip hash as it's already shown
            print(f"   - {k}: {v}")
    else:
        print("\n❌ No record found in 'students' collection.")

    # 3. Check for specific mobile telemetry in the Security Audit Log
    print("\n📂 SECURITY AUDIT LOG (Last 3 events):")
    logs = db.collection("security_audit_log")\
             .where(filter=FieldFilter("actor_id", "==", student_id))\
             .order_by("timestamp", direction="DESCENDING")\
             .limit(3).stream()
    
    async for log in logs:
        l = log.to_dict()
        print(f"   - Time: {l.get('timestamp')}")
        print(f"   - Action: {l.get('action_type')}")
        print(f"   - Hardware Data: {l.get('details')}")
        print(f"   - IP Address: {l.get('ip_address')}")
        print("-" * 40)

if __name__ == "__main__":
    asyncio.run(audit_data())
