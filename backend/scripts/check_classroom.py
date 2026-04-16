import asyncio

from app.core.firebase import db


async def run():
    docs = db.collection("classrooms").limit(1).stream()
    found = False
    async for doc in docs:
        print(doc.to_dict())
        found = True
    if not found:
        print("No classrooms found")


if __name__ == "__main__":
    asyncio.run(run())
