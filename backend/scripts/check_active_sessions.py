
import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def check_active_sessions():
    print("🔍 Checking 'ActiveSessions' collection:")
    docs = await db.collection("ActiveSessions").get()
    for doc in docs:
        print(f"📄 {doc.id}: {doc.to_dict()}")

if __name__ == "__main__":
    asyncio.run(check_active_sessions())
