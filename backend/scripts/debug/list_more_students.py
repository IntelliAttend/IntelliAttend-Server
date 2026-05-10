import asyncio
import os
import sys

# Add backend to path
sys.path.append(os.getcwd())

async def list_more_students():
    from app.core.firebase import db
    docs = await db.collection("students").limit(20).get()
    for doc in docs:
        print(f"ID: '{doc.id}'")

if __name__ == "__main__":
    asyncio.run(list_more_students())
