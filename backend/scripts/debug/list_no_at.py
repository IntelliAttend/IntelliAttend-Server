import asyncio
import os
import sys

# Add backend to path
sys.path.append(os.getcwd())

async def list_no_at():
    async for doc in docs:
        if "@" not in doc.id:
            print(f"ID: '{doc.id}'")

if __name__ == "__main__":
    asyncio.run(list_no_at())
