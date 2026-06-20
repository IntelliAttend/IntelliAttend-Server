import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())



async def run():
    if doc.exists:
        data = doc.to_dict()
    else:
        print("Student not found")


if __name__ == "__main__":
    asyncio.run(run())
