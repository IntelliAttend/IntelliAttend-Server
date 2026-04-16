import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def run():
    print("--- Current Sections ---")
    async for doc in db.collection("sections").stream():
        data = doc.to_dict()
        print(f"ID: {doc.id}, Name: {data.get('section_name')}, Year: {data.get('year')}")


if __name__ == "__main__":
    asyncio.run(run())
