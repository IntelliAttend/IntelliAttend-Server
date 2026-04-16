import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def list_students():
    print("🔍 Fetching first 20 students from database...")
    students_ref = db.collection("students")
    query = students_ref.limit(20).stream()

    count = 0
    async for doc in query:
        count += 1
        data = doc.to_dict()
        print(
            f"👤 Student {count}: {doc.id} | Name: {data.get('full_name') or data.get('name')} | Section: {data.get('section_id')}"
        )


if __name__ == "__main__":
    asyncio.run(list_students())
