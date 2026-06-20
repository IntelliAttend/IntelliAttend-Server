import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())



async def run():
    print("--- Departments ---")
    async for doc in departments:
        print(f"ID: {doc.id}, Data: {doc.to_dict()}")

    print("\n--- Sections (All) ---")
    async for doc in sections:
        print(f"ID: {doc.id}, Data: {doc.to_dict()}")


if __name__ == "__main__":
    asyncio.run(run())
