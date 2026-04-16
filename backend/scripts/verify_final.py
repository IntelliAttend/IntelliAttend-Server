import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def run():
    doc = await db.collection("students").document("23N31A6645").get()
    if doc.exists:
        data = doc.to_dict()
        print(f"Name: {data.get('name')}, Attendance: {data.get('attendance_percentage')}")
    else:
        print("Student not found")


if __name__ == "__main__":
    asyncio.run(run())
