import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def seed_standard_faculty():
    faculty_list = [
        {"id": "FAC01", "name": "MS. T ANUSHA", "email": "ms_t_anusha@mrcet.ac.in"},
        {"id": "FAC02", "name": "Mr. Md. AZHAR", "email": "mr_md_azhar@mrcet.ac.in"},
        {"id": "FAC03", "name": "Mr. K. MAHESH BABU", "email": "k_mahesh_babu@mrcet.ac.in"},
        {"id": "FAC04", "name": "P SREEJA REDDY", "email": "p_sreeja_reddy@mrcet.ac.in"},
        {"id": "FAC05", "name": "Dr Arun Kumar", "email": "dr_arun_kumar@mrcet.ac.in"},
    ]

    print(f"🌱 Seeding {len(faculty_list)} standardized faculty members...")

    for fac in faculty_list:
        doc_id = fac["id"].lower()  # Normalize to lowercase for doc IDs
        print(f"   Processing: {fac['id']} ({fac['name']})")

        # 1. Add to users collection
        user_ref = db.collection("users").document(doc_id)
        await user_ref.set(
            {
                "id": doc_id,
                "email": fac["email"],
                "role": "faculty",
                "name": fac["name"],
                "status": "ACTIVE",
                "account_status": "PENDING_REGISTRATION",  # New accounts start here
                "created_at": datetime.utcnow(),
            },
            merge=True,
        )

        # 2. Add to faculty collection
        fac_ref = db.collection("faculties").document(doc_id)
        await fac_ref.set(
            {
                "faculty_id": doc_id,
                "name": fac["name"],
                "email": fac["email"],
                "department_id": "dept_ci_001",
                "status": "active",
                "created_at": datetime.utcnow(),
            },
            merge=True,
        )

    print("✅ Standardized faculty seeding successful.")


if __name__ == "__main__":
    asyncio.run(seed_standard_faculty())
