import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())



async def get_email():
    fac_id = "fac03"
    print(f"🔍 Looking up email for: {fac_id}")

    if doc.exists:
    else:
        print("❌ Faculty ID not found in database.")


if __name__ == "__main__":
    asyncio.run(get_email())
