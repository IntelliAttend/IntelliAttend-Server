import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def check_session():
    print("🔬 Checking 'active_sessions' for MOCK_SESSION_SAT...")
    doc = await db.collection("active_sessions").document("MOCK_SESSION_SAT").get()
    if doc.exists:
        print(f"✅ Found: {doc.to_dict()}")
    else:
        print("❌ NOT FOUND")


if __name__ == "__main__":
    asyncio.run(check_session())
