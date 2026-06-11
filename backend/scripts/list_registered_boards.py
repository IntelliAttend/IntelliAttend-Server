import asyncio
import os
import sys

# Add backend to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend")))

from app.core.firebase import db

async def list_boards():
    print("--- Registered SmartBoards ---")
    docs = db.collection("smartboards").limit(5).stream()
    async for doc in docs:
        data = doc.to_dict()
        print(f"Doc ID: {doc.id}")
        print(f"  Hardware ID: {data.get('hardware_id')}")
        print(f"  Room ID: {data.get('room_id')}")
        print(f"  Status: {data.get('status')}")
        print("-" * 30)

if __name__ == "__main__":
    asyncio.run(list_boards())
