import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())



async def check_fields():
    print("🔬 Checking 'faculty_stats'...")
        print(f"  Stats Doc: {doc.to_dict()}")

    print("\n🔬 Checking 'courses'...")
        print(f"  Course Doc: {doc.to_dict()}")

    print("\n🔬 Checking 'faculties'...")
        print(f"  Faculty Doc: {doc.to_dict()}")


if __name__ == "__main__":
    asyncio.run(check_fields())
