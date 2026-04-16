import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def run():
    print("--- Institutions ---")
    async for doc in db.collection("institutions").stream():
        print(f"ID: {doc.id}, Data: {doc.to_dict()}")

    print("\n--- Departments ---")
    async for doc in db.collection("departments").stream():
        print(f"ID: {doc.id}, Data: {doc.to_dict()}")

    print("\n--- Subjects ---")
    async for doc in db.collection("subjects").limit(5).stream():
        print(f"ID: {doc.id}, Data: {doc.to_dict()}")

    print("\n--- Classrooms (Sample) ---")
    async for doc in db.collection("classrooms").limit(3).stream():
        print(f"ID: {doc.id}, Data: {doc.to_dict()}")


if __name__ == "__main__":
    asyncio.run(run())
