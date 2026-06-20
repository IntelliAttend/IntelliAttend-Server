import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())



async def check_timetables():
    print("🔬 Checking 'timetables' for FAC03...")
    async for doc in query:
        print(f"  ID: {doc.id} | Data: {doc.to_dict()}")


if __name__ == "__main__":
    asyncio.run(check_timetables())
