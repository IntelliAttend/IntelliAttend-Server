import asyncio
import sys
sys.path.insert(0, 'backend')

from app.core.firebase import db

async def check_subjects():
    print("Checking subjects collection...\n")
    async for doc in db.collection("subjects").stream():
        data = doc.to_dict()
        print(f"Document ID: {doc.id}")
        print(f"Data: {data}")
        print("-" * 80)

if __name__ == "__main__":
    asyncio.run(check_subjects())
