import asyncio
import os
import sys

# Add backend to path
sys.path.append(os.getcwd())

async def list_students():
    from app.core.firebase import db
    print("Listing students starting with 23N31A6645 or 23n31a6645")
    docs = db.collection("students").stream()
    async for doc in docs:
        if doc.id.upper().startswith("23N31A6645"):
            print(f"ID: '{doc.id}' | Data: {doc.to_dict()}")

if __name__ == "__main__":
    asyncio.run(list_students())
