
import asyncio

from app.core.firebase import db


async def run():
    docs = db.collection("students").limit(1).stream()
    found = False
    async for doc in docs:
        print(f"ID: {doc.id}")
        print(f"Data: {doc.to_dict()}")
        found = True
    if not found:
        print("No students found")

if __name__ == "__main__":
    asyncio.run(run())
