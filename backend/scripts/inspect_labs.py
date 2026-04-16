import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def run():
    print("--- Laboratory Subjects ---")
    async for doc in db.collection("subjects").stream():
        data = doc.to_dict()
        name = data.get("subject_name", "").upper()
        if "LAB" in name or data.get("type") == "Laboratory":
            print(f"ID: {doc.id}, Name: {name}, Type: {data.get('type')}")


if __name__ == "__main__":
    asyncio.run(run())
