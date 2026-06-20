import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.services.registration_service import RegistrationService


async def generate_otp():
    email = "fac03@mrcet.ac.in"
    print(f"📧 Generating new OTP for: {email}")

    res = await RegistrationService.initiate_registration(
        identifier=None, role="faculty", email_input=email
    )

    print(f"✅ NEW OTP: {otp}")


if __name__ == "__main__":
    asyncio.run(generate_otp())
