
import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())


async def check_student():
    print("🔍 Checking student document:")
    if doc.exists:
        print(f"📄 {doc.id}: {doc.to_dict()}")
    else:
        print("❌ Student not found.")

if __name__ == "__main__":
    asyncio.run(check_student())
