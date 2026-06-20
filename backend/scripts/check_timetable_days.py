import asyncio
import os
import sys

# Add backend to sys.path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))



async def check():
    days = set()
    async for doc in docs:
    print(f"Days in timetable_slots: {days}")


if __name__ == "__main__":
    asyncio.run(check())
