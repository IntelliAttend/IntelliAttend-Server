
import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def list_collections():
    print("📂 Firestore Collections:")
    async for coll in db.collections():
        print(f" - {coll.id}")

async def check_active_sessions():
    print("\n🔍 Checking 'ActiveSessions' collection:")
    query = db.collection("ActiveSessions").where("status", "==", "active")
    docs = await query.get()
    for doc in docs:
        print(f"📄 {doc.id}: {doc.to_dict()}")

    print("\n🔍 Checking 'active_sessions' collection (if exists):")
    query = db.collection("active_sessions")
    docs = await query.get()
    for doc in docs:
        print(f"📄 {doc.id}: {doc.to_dict()}")

if __name__ == "__main__":
    async def main():
        await list_collections()
        await check_active_sessions()
    asyncio.run(main())
