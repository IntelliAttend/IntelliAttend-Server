import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def run():
    print("--- Classrooms ---")
    classrooms = db.collection("classrooms").stream()
    async for doc in classrooms:
        print(f"ID: {doc.id}, Data: {doc.to_dict()}")


if __name__ == "__main__":
    asyncio.run(run())
