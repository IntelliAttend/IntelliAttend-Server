import asyncio
import os
import sys

sys.path.append(os.getcwd())
from app.core.firebase import db


async def main():
    doc = await db.collection("otps").document("23n31a6645_registration").get()
    if doc.exists:
        print(f"✅ STUDENT OTP: {doc.to_dict().get('otp')}")
    else:
        print("❌ OTP NOT FOUND")


if __name__ == "__main__":
    asyncio.run(main())
