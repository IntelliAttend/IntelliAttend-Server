import asyncio

from app.core.firebase import db


async def fix():
    await db.collection("users").document("faculty_kannaiah").set(
        {
            "id": "faculty_kannaiah",
            "email": "kannaiah@mrcet.ac.in",
            "name": "Dr. Kannaiah",
            "role": "faculty",
        }
    )
    print("✅ Faculty User Fixed")


if __name__ == "__main__":
    asyncio.run(fix())
