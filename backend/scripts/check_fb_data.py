import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())



async def check_firebase_data():
    email = "fac99@mrcet.ac.in"
    print(f"🔍 Checking Firebase data for {email}...")

    # Check users collection

    if user_doc.exists:
        data = user_doc.to_dict()
        print("👤 User Doc found.")
    else:
        print(f"❌ User document for {email} not found.")


if __name__ == "__main__":
    asyncio.run(check_firebase_data())
