import asyncio
import os
import sys

# Add backend to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend")))


async def list_boards():
    print("--- Registered SmartBoards ---")
    async for doc in docs:
        data = doc.to_dict()
        print(f"Doc ID: {doc.id}")
        print("-" * 30)

if __name__ == "__main__":
    asyncio.run(list_boards())
