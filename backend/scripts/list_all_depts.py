import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def run():
    print("--- Existing Departments ---")
    async for doc in db.collection("departments").stream():
        data = doc.to_dict()
        print(f"ID: {doc.id}, Name: {data.get('name')}")


if __name__ == "__main__":
    asyncio.run(run())
