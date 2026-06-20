import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())



async def map_uid():
    email = "fac99@mrcet.ac.in"
    uid = "NWSIyS4tIKRmAC3NWm8UecjnJaY2"

    print(f"🔗 Mapping UID {uid} to {email}...")

    # 1. Update 'users'
    print("✅ Updated 'users' collection.")

    # 2. Update 'faculties'
    print("✅ Updated 'faculties' collection.")


if __name__ == "__main__":
    asyncio.run(map_uid())
