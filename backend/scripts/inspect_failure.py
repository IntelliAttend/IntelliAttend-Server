import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())



async def inspect_failure():
    student_id = "23n31a6645"
    print(f"🔍 Inspecting state for: {student_id}")

    # 1. Check Student Doc
    if student_doc.exists:
        data = student_doc.to_dict()
        print("\n📄 Student Document:")
    else:
        print("❌ Student document NOT found in 'students' collection.")

    # 2. Check User Doc
    if user_doc.exists:
        data = user_doc.to_dict()
        print("\n👤 User Document:")
    else:
        print("❌ User document NOT found in 'users' collection.")

    # 3. Check Audit Logs
    print("\n📜 Recent Audit Logs for this ID:")
    audit_logs = (
    )

    async for log in audit_logs:
        l = log.to_dict()


if __name__ == "__main__":
    asyncio.run(inspect_failure())
