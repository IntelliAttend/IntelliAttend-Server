import asyncio
from app.core.firebase import db

async def peek():
    doc = await db.collection('users').document('admin@mrcet.ac.in').get()
    print(f"USER DATA: {doc.to_dict()}")

if __name__ == "__main__":
    asyncio.run(peek())
