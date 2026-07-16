"""
Seed IV-AIML Overall Attendance Data (July 7-11, 2026)
======================================================
Source: IV-AIML ATTENDENCE(6-7-26 TO 11-7-26).xlsx
Sunday July 6 is excluded (not a working day).

Formula:
  total_sessions = 5 (Mon-Fri: July 7, 8, 9, 10, 11)
  attended_sessions = count of days where value != 'AB'
  attendance_percentage = (attended_sessions / total_sessions) * 100

This script:
  1. Creates an 'OVERALL' course code for aggregate attendance tracking
  2. Assigns 24 unassigned lateral-entry students to CSE-AIML-E_2026
  3. Parses the Excel and populates attendance_summary (idempotent via ON CONFLICT)
"""

import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import openpyxl
from sqlalchemy import text
from app.core.database import get_session_factory

EXCEL_PATH = "/Users/balaseetharamanjaneyulu/Dev/IntelliAttend /IV-AIML ATTENDENCE(6-7-26 TO 11-7-26).xlsx"

INSTITUTION_ID = "mrcet_001"
DEPARTMENT_ID = "dept_ci_001"
ACADEMIC_YEAR = "2026-27"
SEMESTER = "I-Sem"
SECTION_E = "CSE-AIML-E_2026"

# Columns E(5) through I(9) = July 7-11 (Mon-Fri), skipping D(4) = July 6 (Sunday)
WEEKDAY_COLS = [5, 6, 7, 8, 9]
TOTAL_SESSIONS = len(WEEKDAY_COLS)  # 5


def parse_excel():
    """Parse the Excel file and return a list of student attendance dicts."""
    wb = openpyxl.load_workbook(EXCEL_PATH, data_only=True)
    ws = wb["Sheet1"]

    students = []
    for row_idx in range(4, ws.max_row + 1):
        sno = ws.cell(row=row_idx, column=1).value
        roll = ws.cell(row=row_idx, column=2).value
        name = ws.cell(row=row_idx, column=3).value

        if not isinstance(sno, (int, float)) or not roll:
            continue

        # Normalize the roll number (fix encoding issues like À → A)
        roll_clean = str(roll).strip()
        roll_clean = roll_clean.replace("À", "A").replace("à", "a")

        # Count weekday attendance (skip Sunday col D)
        days_present = 0
        for col_idx in WEEKDAY_COLS:
            val = ws.cell(row=row_idx, column=col_idx).value
            if val is not None and val != "AB":
                days_present += 1

        pct = (days_present / TOTAL_SESSIONS) * 100

        students.append({
            "sno": int(sno),
            "roll": roll_clean,
            "name": str(name).strip(),
            "attended": days_present,
            "total": TOTAL_SESSIONS,
            "pct": round(pct, 4),
            "user_id": f"{roll_clean.lower()}@mrcet.ac.in",
        })

    return students


async def seed():
    print("=" * 70)
    print("  IV-AIML Overall Attendance Seeding")
    print("  Source: IV-AIML ATTENDENCE(6-7-26 TO 11-7-26).xlsx")
    print("  Period: July 7-11, 2026 (Sunday July 6 excluded)")
    print("=" * 70)

    # ── 1. Parse Excel ────────────────────────────────────────────────────
    print("\n[1/4] Parsing Excel file...")
    students = parse_excel()
    print(f"   ✓ Parsed {len(students)} students")

    factory = get_session_factory()
    async with factory() as session:
        # ── 2. Create OVERALL course code ─────────────────────────────────
        print("\n[2/4] Creating OVERALL course code...")
        await session.execute(text("""
            INSERT INTO courses (code, institution_id, name, short_name, department_id, credits, created_at, updated_at)
            VALUES (:code, :inst, :name, :short, :dept, :credits, NOW(), NOW())
            ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name
        """), {
            "code": "OVERALL",
            "inst": INSTITUTION_ID,
            "name": "Overall Attendance",
            "short": "Overall",
            "dept": DEPARTMENT_ID,
            "credits": 1,
        })
        await session.commit()
        print("   ✓ OVERALL course code created/verified")

        # ── 3. Fix unassigned lateral-entry students ──────────────────────
        print("\n[3/4] Assigning unassigned lateral-entry students to Section E...")
        res = await session.execute(text("""
            UPDATE student_profiles
            SET section_id = :section_e
            WHERE (roll_number LIKE '24N35A66%')
              AND (section_id IS NULL OR section_id = '')
        """), {"section_e": SECTION_E})
        await session.commit()
        fixed = res.rowcount
        print(f"   ✓ {fixed} lateral-entry students assigned to {SECTION_E}")

        # ── 4. Seed attendance_summary ────────────────────────────────────
        print("\n[4/4] Seeding attendance_summary...")

        # Build a lookup: roll_number → (user_id, section_id)
        res = await session.execute(text("""
            SELECT sp.roll_number, sp.user_id, sp.section_id
            FROM student_profiles sp
            WHERE sp.roll_number LIKE '23N31A66%' OR sp.roll_number LIKE '24N35A66%'
        """))
        db_students = {row[0]: (row[1], row[2]) for row in res.fetchall()}
        print(f"   Found {len(db_students)} AI&ML student profiles in DB")

        inserted = 0
        skipped = 0
        unmatched = []

        for s in students:
            roll = s["roll"]
            if roll not in db_students:
                unmatched.append(roll)
                skipped += 1
                continue

            user_id, section_id = db_students[roll]
            if not section_id:
                section_id = SECTION_E  # Fallback

            await session.execute(text("""
                INSERT INTO attendance_summary
                    (student_id, course_code, section_id, total_sessions,
                     attended_sessions, attendance_percentage, academic_year, semester, updated_at)
                VALUES
                    (:sid, 'OVERALL', :secid, :total, :attended, :pct, :year, :sem, NOW())
                ON CONFLICT ON CONSTRAINT uq_summary_per_enrollment
                DO UPDATE SET
                    total_sessions = EXCLUDED.total_sessions,
                    attended_sessions = EXCLUDED.attended_sessions,
                    attendance_percentage = EXCLUDED.attendance_percentage,
                    updated_at = NOW()
            """), {
                "sid": user_id,
                "secid": section_id,
                "total": s["total"],
                "attended": s["attended"],
                "pct": s["pct"],
                "year": ACADEMIC_YEAR,
                "sem": SEMESTER,
            })
            inserted += 1

        await session.commit()

        # ── Summary ──────────────────────────────────────────────────────
        print(f"\n   ✓ {inserted} attendance summaries upserted")
        if skipped:
            print(f"   ⚠ {skipped} students skipped (unmatched rolls: {unmatched[:10]}...)")

        # ── Verification ─────────────────────────────────────────────────
        print("\n" + "=" * 70)
        print("  VERIFICATION")
        print("=" * 70)

        res = await session.execute(text("""
            SELECT count(*),
                   ROUND(AVG(attendance_percentage)::numeric, 2),
                   MIN(attendance_percentage),
                   MAX(attendance_percentage),
                   SUM(CASE WHEN attendance_percentage = 0 THEN 1 ELSE 0 END),
                   SUM(CASE WHEN attendance_percentage = 100 THEN 1 ELSE 0 END)
            FROM attendance_summary
            WHERE course_code = 'OVERALL' AND academic_year = :year
        """), {"year": ACADEMIC_YEAR})
        row = res.fetchone()
        print(f"  Total records:    {row[0]}")
        print(f"  Average %:        {row[1]}%")
        print(f"  Min %:            {row[2]}%")
        print(f"  Max %:            {row[3]}%")
        print(f"  Students at 0%:   {row[4]}")
        print(f"  Students at 100%: {row[5]}")

        # Section-wise breakdown
        res = await session.execute(text("""
            SELECT section_id,
                   count(*),
                   ROUND(AVG(attendance_percentage)::numeric, 2)
            FROM attendance_summary
            WHERE course_code = 'OVERALL' AND academic_year = :year
            GROUP BY section_id
            ORDER BY section_id
        """), {"year": ACADEMIC_YEAR})
        rows = res.fetchall()
        print(f"\n  Section-wise:")
        for r in rows:
            print(f"    {r[0]}: {r[1]} students, avg {r[2]}%")

        # Formula verification
        print(f"\n  Formula: attendance_percentage = (attended_sessions / {TOTAL_SESSIONS}) × 100")
        print(f"  Period: July 7-11, 2026 (5 weekdays, Sunday excluded)")
        print("=" * 70)


if __name__ == "__main__":
    asyncio.run(seed())
