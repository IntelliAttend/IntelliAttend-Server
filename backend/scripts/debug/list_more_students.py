import asyncio
import os
import sys

# Add backend to path
sys.path.append(os.getcwd())

async def list_more_students():
    for doc in docs:
        print(f"ID: '{doc.id}'")

if __name__ == "__main__":
    asyncio.run(list_more_students())
