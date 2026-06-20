import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())



async def check_audit():
    user_id = "FAC03"
    print(f"🔍 Audit Log for: {user_id}")

    query = (
    )

    async for doc in query:
        d = doc.to_dict()


if __name__ == "__main__":
    asyncio.run(check_audit())
