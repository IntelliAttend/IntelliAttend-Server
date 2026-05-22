import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.redis import init_redis, close_redis
from app.services.registration_service import RegistrationService


async def generate_otp():
    await init_redis()

    email = "fac03@mrcet.ac.in"
    print(f"📧 Generating new OTP for: {email}")

    res = await RegistrationService.initiate_registration(
        email=email, role="faculty"
    )

    otp = res.get("debug_otp")
    print(f"✅ NEW OTP: {otp}")
    print(f"✅ Internal ID Resolved: {res.get('id')}")

    await close_redis()


if __name__ == "__main__":
    asyncio.run(generate_otp())
