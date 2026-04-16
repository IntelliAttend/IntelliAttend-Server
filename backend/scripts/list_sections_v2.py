import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def run():
    sections = db.collection("sections").stream()
    async for doc in sections:
        data = doc.to_dict()
        print(f"ID: {doc.id}, Name: {data.get('section_name') or data.get('name')}")


if __name__ == "__main__":
    asyncio.run(run())
