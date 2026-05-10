"""
Dry-Run Seed Script — Tier 0 CI-301
=====================================
Seeds exactly the Firestore documents and Firebase Auth accounts needed for
the Tier 0 Dry Run in Room CI-301 on Monday morning.

WHY NOT seed_timetable_data.py
  The existing script has schema drift:
    - Uses `day` instead of `day_of_week`  (student.py:282 queries day_of_week)
    - Uses `room_number` instead of `classroom_id`  (student.py:301 reads classroom_id)
  Running it would produce an empty timetable on the student app with no error.
  This script uses the correct field names from the backend source of truth.

USAGE
  python scripts/seed_dryrun.py [--auth]

  --auth    Also create Firebase Auth users for the 3 students + 1 faculty
            with the correct custom claims. Requires service account with
            auth.admin permissions. Skipped by default to allow Firestore-only
            seeding when auth state already exists.

⚠️  BEFORE RUNNING: replace expected_latitude / expected_longitude below with
    the real GPS coordinates of Room CI-301 measured on-site. The placeholder
    values (17.5956 / 78.4866) are approximately MRCET campus center.
"""

import argparse
import os
import sys

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import firebase_admin
from firebase_admin import firestore

from app.core.firebase import initialize_firebase

parser = argparse.ArgumentParser(description="Seed dry-run data for CI-301")
parser.add_argument(
    "--auth",
    action="store_true",
    help="Create Firebase Auth users + custom claims (requires auth.admin scope)",
)
args = parser.parse_args()

if not firebase_admin._apps:
    initialize_firebase()

db = firestore.client()
TS = firestore.SERVER_TIMESTAMP

print("🌱 Seeding institutions/mrcet_001 ...")
db.collection("institutions").document("mrcet_001").set(
    {
        "institution_id": "mrcet_001",
        "name": "Malla Reddy College of Engineering & Technology",
        "address": "Maisammaguda, Dhulapally Post, Secunderabad–500100",
        "created_at": TS,
    }
)

print("🌱 Seeding departments/dept_cse_001 ...")
db.collection("departments").document("dept_cse_001").set(
    {
        "department_id": "dept_cse_001",
        "institution_id": "mrcet_001",
        "name": "Department of Computer Science and Engineering",
        "created_at": TS,
    }
)

print("🌱 Seeding faculty/faculty_test_prof ...")
db.collection("faculties").document("faculty_test_prof").set(
    {
        "faculty_id": "faculty_test_prof",
        "name": "Prof. Test Faculty",
        "title": "Prof.",
        "department_id": "dept_cse_001",
        "email": "prof_test@mrcet.ac.in",
        "role": "faculty",
        "created_at": TS,
    }
)

print("🌱 Seeding subjects/CS_ML_301 ...")
db.collection("subjects").document("CS_ML_301").set(
    {
        "subject_id": "CS_ML_301",
        # Both pairs written because student.py:301 reads subject_name/subject_code
        # while some older code paths use name/code. Cheaper to duplicate than
        # to track down every caller.
        "code": "CS_ML_301",
        "subject_code": "CS_ML_301",
        "name": "Machine Learning",
        "subject_name": "Machine Learning",
        "short_name": "ML",
        "department_id": "dept_cse_001",
        "type": "theory",
        "created_at": TS,
    }
)

print("🌱 Seeding classrooms/CI_301 ...")
db.collection("classrooms").document("CI_301").set(
    {
        "classroom_id": "CI_301",
        "room_id": "CI_301",
        "room_number": "CI-301",
        "building": "Computational Intelligence Block",
        "floor": 3,
        "department_id": "dept_cse_001",
        "capacity": 60,
        # ⚠️ MEASURE ON-SITE — replace with actual coordinates of CI-301
        # A 30 m radius is forgiving for indoor GPS but tight enough to reject
        # a student standing in the corridor outside.
        "expected_latitude": 17.5956,
        "expected_longitude": 78.4866,
        "geofence_radius_meters": 30,
        "created_at": TS,
    }
)

print("🌱 Seeding sections/CSE_A_2025 ...")
db.collection("sections").document("CSE_A_2025").set(
    {
        "section_id": "CSE_A_2025",
        "department_id": "dept_cse_001",
        "section_name": "A",
        "academic_year": "2025-26",
        "semester": "I-Sem",
        "default_classroom_id": "CI_301",
        "class_incharge_id": "faculty_test_prof",
        "total_students": 3,
        "created_at": TS,
    }
)

print("🌱 Seeding 3 test students ...")
students = [
    ("23N31A6601", "Test Student One"),
    ("23N31A6602", "Test Student Two (iPhone)"),
    ("23N31A6603", "Test Student Three (No Biometrics)"),
]
for roll, name in students:
    db.collection("students").document(roll).set(
        {
            "student_id": roll,
            "roll_number": roll,
            "name": name,
            "email": f"{roll.lower()}@mrcet.ac.in",
            "department": "CSE",
            "department_id": "dept_cse_001",
            "section_id": "CSE_A_2025",
            "is_registered": True,
            "profileImage": None,
            "created_at": TS,
        }
    )
    print(f"   ✓ students/{roll}")

print("🌱 Seeding timetable_slots — Monday 10:00 ML in CI-301 ...")
# Critical field names (DO NOT use the old seed_timetable_data.py values):
#   day_of_week  (NOT day)
#   classroom_id (NOT room_number)
#   start_time   in "HH:mm" 24-hour string
db.collection("timetable_slots").add(
    {
        "section_id": "CSE_A_2025",
        "day_of_week": "Monday",
        "start_time": "10:00",
        "end_time": "11:00",
        "subject_id": "CS_ML_301",
        "classroom_id": "CI_301",
        "faculty_id": "faculty_test_prof",
        "is_lab": False,
        "is_break": False,
        "academic_year": "2025-26",
        "created_at": TS,
    }
)

print("\n✅ Firestore seed complete.\n")

# ──────────────────────────────────────────────────────────────────────────────
# Optional: Firebase Auth users + custom claims
# ──────────────────────────────────────────────────────────────────────────────
if args.auth:
    from firebase_admin import auth

    print("🔐 Creating Firebase Auth users ...")

    try:
        faculty_user = auth.create_user(
            email="prof_test@mrcet.ac.in",
            password="DryRun2026!",
            display_name="Prof. Test Faculty",
        )
        auth.set_custom_user_claims(
            faculty_user.uid,
            {
                "role": "faculty",
                "faculty_id": "faculty_test_prof",
                "department_id": "dept_cse_001",
            },
        )
        print(f"   ✓ faculty  prof_test@mrcet.ac.in  uid={faculty_user.uid}")
    except auth.EmailAlreadyExistsError:
        print("   ⚠️  prof_test@mrcet.ac.in already exists — skipping creation")

    for roll, name in students:
        email = f"{roll.lower()}@mrcet.ac.in"
        try:
            student_user = auth.create_user(
                email=email,
                password="DryRun2026!",
                display_name=name,
            )
            auth.set_custom_user_claims(
                student_user.uid,
                {
                    "role": "student",
                    "student_id": roll,
                    "section_id": "CSE_A_2025",
                    "department_id": "dept_cse_001",
                },
            )
            print(f"   ✓ student  {email}  uid={student_user.uid}")
        except auth.EmailAlreadyExistsError:
            print(f"   ⚠️  {email} already exists — skipping creation")

    print("\n✅ Auth users created.\n")
else:
    print(
        "ℹ️  Skipping Auth user creation. Run with --auth to create Firebase Auth "
        "accounts + custom claims for the 3 students and 1 faculty member.\n"
        "   Without correct custom claims (role, student_id, section_id), the student\n"
        "   app JWT will have no section_id and the active-session listener will return nothing."
    )

print(
    "\n📋 SANITY CHECK — run these after seeding to confirm data is wired correctly:\n"
    "\n"
    "  # Student sees Monday's ML slot:\n"
    "  curl -H 'Authorization: Bearer $STUDENT_JWT' \\\n"
    "    \"$API/api/v1/student/timetable?date=<next-monday-YYYY-MM-DD>\"\n"
    "\n"
    "  # Faculty sees the same slot:\n"
    "  curl -H 'Authorization: Bearer $FACULTY_JWT' \\\n"
    "    \"$API/api/v1/faculty/timetable?date=<next-monday-YYYY-MM-DD>\"\n"
    "\n"
    "  Both must return subject_name='Machine Learning' and room_number='CI-301'.\n"
    "  If either is empty, check day_of_week spelling and section_id in timetable_slots.\n"
    "\n"
    "⚠️  Remember to replace expected_latitude/expected_longitude in classrooms/CI_301\n"
    "   with the real on-site GPS coordinates before the dry run!\n"
)
