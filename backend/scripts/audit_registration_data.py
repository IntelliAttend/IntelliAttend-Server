import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())




async def audit_data():
    student_id = "23n31a6645"
    print(f"📊 FULL DATA AUDIT: Student {student_id}")
    print("=" * 60)

    # 1. Inspect the 'users' collection (Unified Auth Profile)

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

    if student_doc.exists:
        print("\n📂 DATABASE COLLECTION: 'students'")
        data = student_doc.to_dict()
        for k, v in data.items():
            if k == "password_hash":
                continue  # Skip hash as it's already shown
            print(f"   - {k}: {v}")
    else:
        print("\n❌ No record found in 'students' collection.")

    # 3. Check for specific mobile telemetry in the Security Audit Log
    print("\n📂 SECURITY AUDIT LOG (Last 3 events):")
    logs = (
    )

    async for log in logs:
        l = log.to_dict()
        print("-" * 40)


if __name__ == "__main__":
    asyncio.run(audit_data())
