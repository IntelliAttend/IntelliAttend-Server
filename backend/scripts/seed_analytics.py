import asyncio
import os
import random
import sys

# Add project root to path
sys.path.append(os.getcwd())




async def seed_analytics_data():
    print("🌱 Seeding real-time analytics data using ACTUAL database users...")

    faculty_email = "fac99@mrcet.ac.in"
    # We'll seed for the Robotics and AI courses we created earlier
    courses_to_seed = ["COURSE_ROBOTICS_fac99", "COURSE_AI_fac99", "COURSE_MATHS_fac99"]

    # 1. Seed `faculty_stats`
    print(f"📊 Updating faculty_stats for {faculty_email}...")
    stats_data = {
        "faculty_email": faculty_email,
        "department_average": 79.2,
        "live_present_count": 52,
        "total_expected_strength": 64,
        "attendance_trend": [
            {"day": "Mon", "count": 480},
            {"day": "Tue", "count": 510},
            {"day": "Wed", "count": 495},
            {"day": "Thu", "count": 420},
            {"day": "Fri", "count": 530},
            {"day": "Sat", "count": 390},
        ],
        "section_performance": [
            {"section": "CSE-A", "percentage": 84},
            {"section": "CSE-B", "percentage": 71},
            {"section": "IT-A", "percentage": 89},
        ],
    }

    # 2. Fetch REAL students from a specific section
    print("🔍 Fetching real students from section 'ci_2025_a'...")
    students_query = (
    )

    real_students = []
    async for doc in students_query:
        data = doc.to_dict()
        real_students.append(
            {
                "id": doc.id,
            }
        )

    if not real_students:
        print("⚠️ No real students found in 'ci_2025_a'. Trying general fetch...")
        async for doc in general_query:
            data = doc.to_dict()
            real_students.append(
                {
                    "id": doc.id,
                }
            )

    if not real_students:
        print("❌ Still no students found. Cannot seed performance data.")
        return

    print(
        f"📈 Seeding course_performance for {len(real_students)} real students across {len(courses_to_seed)} courses..."
    )

    total_classes = 45

    for course_id in courses_to_seed:
        count = 0
        for student in real_students:
            # Randomly assign some as defaulters to make the UI interesting
            is_defaulter = random.random() < 0.2  # 20% chance to be a defaulter

            if is_defaulter:
                attended = random.randint(10, 30)  # < 75%
            else:
                attended = random.randint(34, 45)  # >= 75%

            percentage = round(attended / total_classes, 2)
            doc_id = f"{course_id}_{student['id']}"

            perf_data = {
                "course_id": course_id,
                "student_id": student["id"],
                "student_name": student["name"],
                "attended_count": attended,
                "total_classes": total_classes,
                "percentage": percentage,
            }
            count += 1
        print(f"   ✅ Seeded {count} performance records for {course_id}")

    print("🏁 REAL-USER SEEDING COMPLETE.")


if __name__ == "__main__":
    asyncio.run(seed_analytics_data())
