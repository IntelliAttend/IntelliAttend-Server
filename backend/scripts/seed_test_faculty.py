import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def seed_test_faculty():
    test_id = "faculty_ms_t_anusha"
    print(f"🌱 Seeding test faculty: {test_id}")

    # 1. Add to users collection
    user_ref = db.collection("users").document(test_id)
    await user_ref.set(
        {
            "id": test_id,
            "email": "ms_t_anusha@mrcet.ac.in",
            "role": "faculty",
            "name": "MS. T ANUSHA",
            "status": "ACTIVE",
            "created_at": datetime.utcnow(),
        }
    )

    # 2. Add to faculty collection
    fac_ref = db.collection("faculties").document(test_id)
    await fac_ref.set(
        {
            "faculty_id": test_id,
            "name": "MS. T ANUSHA",
            "email": "ms_t_anusha@mrcet.ac.in",
            "department_id": "dept_ci_001",
            "status": "active",
            "created_at": datetime.utcnow(),
        }
    )

    print("✅ Seed successful.")


if __name__ == "__main__":
    asyncio.run(seed_test_faculty())
