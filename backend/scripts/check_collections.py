
import asyncio
import os
import sys

# Add backend to sys.path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.firebase import db


async def check():
    print("Checking collections...")
    collections = ["rooms", "classrooms", "campuses", "blocks", "floors"]
    for col in collections:
        print(f"\nCollection: {col}")
        docs = db.collection(col).limit(5).stream()
        async for doc in docs:
            print(f"  - {doc.id}")
            data = doc.to_dict()
            print(f"    Data keys: {list(data.keys())}")

if __name__ == "__main__":
    asyncio.run(check())
