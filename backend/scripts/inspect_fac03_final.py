import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())



async def inspect_final():
    user_id = "FAC03"
    print(f"🕵️ FINAL INSPECTION: {user_id}")
    print("=" * 50)

    # 1. Inspect 'users' collection (The Auth Record)
    if user_doc.exists:
        data = user_doc.to_dict()
        print("\n[USERS COLLECTION]")
        print(
        )
    else:
        print(f"❌ User doc {user_id} not found in 'users'")

    # 2. Inspect 'faculty' collection (The Profile Record)
    if fac_doc.exists:
        data = fac_doc.to_dict()
        print("\n[FACULTY COLLECTION]")
    else:
        print(f"❌ Faculty doc {user_id} not found in 'faculty'")

    # 3. Check Audit Logs
    print("\n[AUDIT LOGS]")
    audit_stream = (
    )
    async for audit in audit_stream:
        a_data = audit.to_dict()
        print(
        )


if __name__ == "__main__":
    asyncio.run(inspect_final())
