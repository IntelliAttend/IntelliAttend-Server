import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())



async def run():
    print("--- Classrooms ---")
    async for doc in classrooms:
        print(f"ID: {doc.id}, Data: {doc.to_dict()}")


if __name__ == "__main__":
    asyncio.run(run())
