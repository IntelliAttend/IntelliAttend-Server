import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())



async def run():
    print("--- Timetable Slots (Sample) ---")
        print(f"ID: {doc.id}, Data: {doc.to_dict()}")


if __name__ == "__main__":
    asyncio.run(run())
