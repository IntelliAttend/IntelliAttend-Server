import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())



async def list_students():
    print("🔍 Fetching first 20 students from database...")

    count = 0
    async for doc in query:
        count += 1
        data = doc.to_dict()
        print(
        )


if __name__ == "__main__":
    asyncio.run(list_students())
