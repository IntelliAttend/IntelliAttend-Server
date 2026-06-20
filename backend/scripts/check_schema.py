import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())



async def check_schema():
    print("🔬 Checking 'subjects' schema:")
        print(f"  ID: {doc.id} | Data: {doc.to_dict()}")

    print("\n🔬 Checking 'sections' schema:")
        print(f"  ID: {doc.id} | Data: {doc.to_dict()}")

    print("\n🔬 Checking 'students' schema:")
        print(f"  ID: {doc.id} | Data: {doc.to_dict()}")


if __name__ == "__main__":
    asyncio.run(check_schema())
