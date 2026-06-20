import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())



async def get_slot():
    if doc.exists:
        print(f"✅ Slot Data: {doc.to_dict()}")
    else:
        print("❌ Slot not found.")


if __name__ == "__main__":
    asyncio.run(get_slot())
