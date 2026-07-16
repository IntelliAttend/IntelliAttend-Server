#!/usr/bin/env python3
"""
═══════════════════════════════════════════════════════════════════════
 IntelliAttend — Excel → PostgreSQL Full Data Sync  (v2 - robust)
═══════════════════════════════════════════════════════════════════════
"""
import re
import sys
import traceback
from collections import Counter, defaultdict
from datetime import datetime, timezone

import openpyxl
import psycopg2
import psycopg2.extras

# ─── Config ────────────────────────────────────────────────────────────
EXCEL = "/Users/balaseetharamanjaneyulu/Dev/IntelliAttend /TOTAL DATABASE B.TECH 2027 PASSING OUT BATCH UPTO 3_2(1482).xlsx"
DSN   = "host=localhost dbname=intelliattend_school user=intelliattend password=intelliattend_dev"
INSTITUTION_ID = "mrcet"
NOW = datetime.now(timezone.utc).replace(tzinfo=None)

BRANCH_MAP = {
    "CSE AIML":  ("dept_ci_001",   "Artificial Intelligence and Machine Learning", "AIML",    "btech_aiml",    "B.Tech CSE (AI & ML)",            "AIML"),
    "CSE":       ("dept_cse",      "Computer Science and Engineering",             "CSE",     "btech_cse",     "B.Tech CSE",                      "CSE"),
    "CSE-DS":    ("dept_cse_ds",   "Computer Science and Engineering (Data Science)", "CSE-DS","btech_cse_ds",  "B.Tech CSE (Data Science)",       "CSE-DS"),
    "CSE-CS":    ("dept_cse_cs",   "Computer Science and Engineering (Cyber Security)", "CSE-CS","btech_cse_cs","B.Tech CSE (Cyber Security)",     "CSE-CS"),
    "CSIT":      ("dept_csit",     "Computer Science and Information Technology",  "CSIT",    "btech_csit",    "B.Tech CS&IT",                    "CSIT"),
    "ECE":       ("dept_ece",      "Electronics and Communication Engineering",    "ECE",     "btech_ece",     "B.Tech ECE",                      "ECE"),
    "EEE":       ("dept_eee",      "Electrical and Electronics Engineering",       "EEE",     "btech_eee",     "B.Tech EEE",                      "EEE"),
    "MECH":      ("dept_mech",     "Mechanical Engineering",                       "MECH",    "btech_mech",    "B.Tech Mechanical Engineering",   "MECH"),
    "AERO":      ("dept_aero",     "Aeronautical Engineering",                     "AERO",    "btech_aero",    "B.Tech Aeronautical Engineering", "AERO"),
}

# ─── Helpers ──────────────────────────────────────────────────────────
def norm_branch(raw):
    if not raw: return ""
    b = raw.strip().upper()
    if b in ("CSE AIML", "CSE-AIML", "CSE - AIML"): return "CSE AIML"
    if b in ("CSIT", "CS&IT"): return "CSIT"
    return b

def norm_admission(raw):
    if not raw: return None
    t = raw.strip().upper()
    if any(k in t for k in ("COUNSEL", "CONSIL", "COUNCIL", "COUNCE")):
        return "COUNSELING"
    if any(k in t for k in ("MANAG", "MGMT")):
        return "MANAGEMENT"
    if "LATERAL" in t:
        return "LATERAL_ENTRY"
    return t

def parse_score(raw):
    if raw is None: return None
    try: return float(str(raw).strip().replace(",", "."))
    except ValueError: return None

def parse_year(raw):
    if raw is None: return None
    s = str(raw).strip()
    if "-" in s and len(s) > 4:
        for p in reversed(s.split("-")):
            try:
                y = int(p.strip())
                if y > 1900: return y
            except ValueError: continue
    try:
        y = int(s)
        return y if y > 1900 else None
    except ValueError: return None

def parse_dob(raw):
    if raw is None: return None
    if isinstance(raw, datetime): return raw.date()
    s = str(raw).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%m/%d/%Y"):
        try: return datetime.strptime(s, fmt).date()
        except ValueError: continue
    return None

def parse_int(raw):
    if raw is None: return None
    try: return int(float(str(raw).strip()))
    except (ValueError, OverflowError): return None

def clean_phone(raw):
    if not raw: return None
    p = re.sub(r"[^\d+]", "", str(raw).strip())
    return p if len(p) >= 10 else None


# ═══════════════════════════════════════════════════════════════════════
# 1. READ EXCEL
# ═══════════════════════════════════════════════════════════════════════
print("╔══════════════════════════════════════════════════════════════╗")
print("║  Reading Excel master data …                               ║")
print("╚══════════════════════════════════════════════════════════════╝")

wb = openpyxl.load_workbook(EXCEL, data_only=True)
ws1 = wb["Sheet1"]
excel_students = {}

for row_idx in range(8, ws1.max_row + 1):  # data starts row 8 (header row 7)
    rollno_raw = ws1.cell(row=row_idx, column=2).value
    if not rollno_raw or str(rollno_raw).strip() in ("", "ROLLNO"):
        continue
    rollno = str(rollno_raw).strip().upper()
    branch = norm_branch(str(ws1.cell(row=row_idx, column=4).value or ""))
    if not branch or branch == "BRANCH":
        continue

    name = ws1.cell(row=row_idx, column=3).value
    excel_students[rollno] = {
        "rollno": rollno,
        "name": str(name).strip() if name else None,
        "branch": branch,
        "first_name": (ws1.cell(row=row_idx, column=5).value or "").strip() or None,
        "middle_name": (ws1.cell(row=row_idx, column=6).value or "").strip() or None,
        "last_name": (ws1.cell(row=row_idx, column=7).value or "").strip() or None,
        "personal_email": (ws1.cell(row=row_idx, column=8).value or "").strip() or None,
        "phone": clean_phone(ws1.cell(row=row_idx, column=9).value),
        "dob": parse_dob(ws1.cell(row=row_idx, column=10).value),
        "gender": (ws1.cell(row=row_idx, column=11).value or "").strip().upper().replace("GENDER", "") or None,
        "ssc_school": (ws1.cell(row=row_idx, column=12).value or "").strip() or None,
        "ssc_score": parse_score(ws1.cell(row=row_idx, column=13).value),
        "ssc_passout_year": parse_year(ws1.cell(row=row_idx, column=14).value),
        "inter_college": (ws1.cell(row=row_idx, column=15).value or "").strip() or None,
        "inter_score": parse_score(ws1.cell(row=row_idx, column=16).value),
        "inter_passout_year": parse_year(ws1.cell(row=row_idx, column=17).value),
        "diploma_college": (ws1.cell(row=row_idx, column=18).value or "").strip() or None,
        "diploma_score": parse_score(ws1.cell(row=row_idx, column=19).value),
        "diploma_passout_year": parse_year(ws1.cell(row=row_idx, column=20).value),
        "backlogs_count": parse_int(ws1.cell(row=row_idx, column=21).value),
        "btech_cgpa": parse_score(ws1.cell(row=row_idx, column=22).value),
        "entrance_rank": parse_int(ws1.cell(row=row_idx, column=25).value),
        "admission_type": norm_admission(str(ws1.cell(row=row_idx, column=26).value or "")),
        "father_name": (ws1.cell(row=row_idx, column=27).value or "").strip() or None,
        "father_phone": clean_phone(ws1.cell(row=row_idx, column=28).value),
        "permanent_address": (ws1.cell(row=row_idx, column=29).value or "").strip() or None,
    }

# Sheet2: supplemental students
ws2 = wb["Sheet2"]
for row_idx in range(1, ws2.max_row + 1):
    rollno_raw = ws2.cell(row=row_idx, column=1).value
    if not rollno_raw or str(rollno_raw).strip() == "":
        continue
    rollno = str(rollno_raw).strip().upper()
    if rollno in excel_students:
        continue
    branch = norm_branch(str(ws2.cell(row=row_idx, column=3).value or ""))
    name = ws2.cell(row=row_idx, column=2).value
    excel_students[rollno] = {
        "rollno": rollno,
        "name": str(name).strip() if name else None,
        "branch": branch if branch else "CSE AIML",
        "personal_email": (ws2.cell(row=row_idx, column=7).value or "").strip() or None,
        "phone": clean_phone(ws2.cell(row=row_idx, column=8).value),
        "dob": parse_dob(ws2.cell(row=row_idx, column=9).value),
        "gender": (ws2.cell(row=row_idx, column=10).value or "").strip().upper() or None,
        "ssc_school": (ws2.cell(row=row_idx, column=11).value or "").strip() or None,
        "ssc_score": parse_score(ws2.cell(row=row_idx, column=12).value),
        "ssc_passout_year": parse_year(ws2.cell(row=row_idx, column=13).value),
        "inter_college": (ws2.cell(row=row_idx, column=14).value or "").strip() or None,
        "inter_score": parse_score(ws2.cell(row=row_idx, column=15).value),
        "inter_passout_year": parse_year(ws2.cell(row=row_idx, column=16).value),
        "diploma_college": (ws2.cell(row=row_idx, column=17).value or "").strip() or None,
        "diploma_score": parse_score(ws2.cell(row=row_idx, column=18).value),
        "diploma_passout_year": parse_year(ws2.cell(row=row_idx, column=19).value),
    }
wb.close()

print(f"  ✓ Read {len(excel_students)} students from Excel")
for b, c in sorted(Counter(s["branch"] for s in excel_students.values()).items(), key=lambda x: -x[1]):
    print(f"    {b}: {c}")


# ═══════════════════════════════════════════════════════════════════════
# 2. SYNC TO DATABASE (auto-commit mode → each statement commits)
# ═══════════════════════════════════════════════════════════════════════
print("\n╔══════════════════════════════════════════════════════════════╗")
print("║  Syncing to PostgreSQL …                                   ║")
print("╚══════════════════════════════════════════════════════════════╝")

conn = psycopg2.connect(DSN)
conn.autocommit = True  # each statement auto-commits (no rollback cascade)
cur = conn.cursor()

# ─── 2A: DEPARTMENTS ──────────────────────────────────────────────────
print("\n── Creating departments ──")
for branch, (dept_id, dept_name, dept_code, *_) in BRANCH_MAP.items():
    cur.execute("""
        INSERT INTO departments (id, institution_id, name, code, created_at)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, code = EXCLUDED.code
    """, (dept_id, INSTITUTION_ID, dept_name, dept_code, NOW))
    print(f"  ✓ {dept_id} → {dept_name}")

# ─── 2B: PROGRAMS ────────────────────────────────────────────────────
print("\n── Creating programs ──")
# Remove old program if exists
cur.execute("UPDATE student_profiles SET program_id = NULL WHERE program_id = 'btech_default'")
cur.execute("DELETE FROM programs WHERE id = 'btech_default'")

for branch, (dept_id, _, _, prog_id, prog_name, prog_code) in BRANCH_MAP.items():
    cur.execute("""
        INSERT INTO programs (id, department_id, name, code, duration_years, created_at)
        VALUES (%s, %s, %s, %s, 4, %s)
        ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, code = EXCLUDED.code, department_id = EXCLUDED.department_id
    """, (prog_id, dept_id, prog_name, prog_code, NOW))
    print(f"  ✓ {prog_id} → {prog_name}")

# ─── 2C: MARK PLACEHOLDER STUDENTS AS INACTIVE ───────────────────────
print("\n── Marking placeholder students as inactive ──")
for rn in ["23N31A6608", "23N31A6659", "23N31A6660"]:
    cur.execute("UPDATE users SET is_active = FALSE, updated_at = %s WHERE id = %s",
                (NOW, f"{rn.lower()}@mrcet.ac.in"))
    print(f"  ✓ {rn} → inactive")

# ─── 2D: GET EXISTING STUDENTS ───────────────────────────────────────
print("\n── Fetching existing student data ──")
cur.execute("""
    SELECT sp.roll_number, u.id, u.name, sp.id as sp_id, sp.section_id
    FROM student_profiles sp JOIN users u ON u.id = sp.user_id
    WHERE u.role = 'student'
""")
existing = {}
for row in cur.fetchall():
    existing[row[0].upper()] = {"user_id": row[1], "db_name": row[2], "sp_id": row[3], "section_id": row[4]}
print(f"  Found {len(existing)} existing student profiles")

# ─── 2E: FIX EXISTING STUDENTS ───────────────────────────────────────
print("\n── Fixing existing student data ──")
name_fixed = 0
data_updated = 0

for rollno, excel_data in excel_students.items():
    if rollno not in existing:
        continue
    db = existing[rollno]
    excel_name = excel_data.get("name")
    branch = excel_data.get("branch", "")
    dept_id = BRANCH_MAP.get(branch, (None,))[0]
    prog_id = BRANCH_MAP.get(branch, (None, None, None, None))[3] if branch in BRANCH_MAP else None

    # Fix name if different
    if excel_name and excel_name.strip().upper() != (db["db_name"] or "").strip().upper():
        cur.execute("UPDATE users SET name = %s, updated_at = %s WHERE id = %s",
                    (excel_name.upper(), NOW, db["user_id"]))
        name_fixed += 1

    # Update phone
    if excel_data.get("phone"):
        cur.execute("UPDATE users SET phone = COALESCE(NULLIF(phone, ''), %s) WHERE id = %s",
                    (excel_data["phone"], db["user_id"]))

    # Update all extended fields
    cur.execute("""
        UPDATE student_profiles SET
            dob = COALESCE(%s, dob),
            gender = COALESCE(%s, gender),
            personal_email = COALESCE(%s, personal_email),
            father_name = COALESCE(%s, father_name),
            father_phone = COALESCE(%s, father_phone),
            permanent_address = COALESCE(%s, permanent_address),
            admission_type = COALESCE(%s, admission_type),
            entrance_rank = COALESCE(%s, entrance_rank),
            ssc_school = COALESCE(%s, ssc_school),
            ssc_score = COALESCE(%s, ssc_score),
            ssc_passout_year = COALESCE(%s, ssc_passout_year),
            inter_college = COALESCE(%s, inter_college),
            inter_score = COALESCE(%s, inter_score),
            inter_passout_year = COALESCE(%s, inter_passout_year),
            diploma_college = COALESCE(%s, diploma_college),
            diploma_score = COALESCE(%s, diploma_score),
            diploma_passout_year = COALESCE(%s, diploma_passout_year),
            btech_cgpa = COALESCE(%s, btech_cgpa),
            backlogs_count = COALESCE(%s, backlogs_count),
            department_id = COALESCE(%s, department_id),
            program_id = COALESCE(%s, program_id),
            updated_at = %s
        WHERE id = %s
    """, (
        excel_data.get("dob"), excel_data.get("gender"), excel_data.get("personal_email"),
        excel_data.get("father_name"), excel_data.get("father_phone"), excel_data.get("permanent_address"),
        excel_data.get("admission_type"), excel_data.get("entrance_rank"),
        excel_data.get("ssc_school"), excel_data.get("ssc_score"), excel_data.get("ssc_passout_year"),
        excel_data.get("inter_college"), excel_data.get("inter_score"), excel_data.get("inter_passout_year"),
        excel_data.get("diploma_college"), excel_data.get("diploma_score"), excel_data.get("diploma_passout_year"),
        excel_data.get("btech_cgpa"), excel_data.get("backlogs_count"),
        dept_id, prog_id, NOW, db["sp_id"],
    ))
    data_updated += 1

print(f"  ✓ Fixed {name_fixed} name mismatches")
print(f"  ✓ Updated extended fields for {data_updated} existing students")

# ─── 2F: INSERT MISSING STUDENTS ─────────────────────────────────────
print("\n── Inserting missing students ──")
existing_rolls = set(existing.keys())
missing = {rn: d for rn, d in excel_students.items() if rn not in existing_rolls}
print(f"  Students to insert: {len(missing)}")

inserted = 0
errors = []

for rollno, data in sorted(missing.items()):
    user_id = f"{rollno.lower()}@mrcet.ac.in"
    email = f"{rollno}@mrcet.ac.in"
    name = (data.get("name") or f"Student {rollno}").upper()
    branch = data.get("branch", "")

    if rollno.startswith("24N35A"):
        enrollment_year = 2024
    elif rollno.startswith("22N31A"):
        enrollment_year = 2022
    else:
        enrollment_year = 2023

    dept_id = BRANCH_MAP.get(branch, (None,))[0]
    prog_id = BRANCH_MAP.get(branch, (None, None, None, None))[3] if branch in BRANCH_MAP else None

    try:
        # Insert user
        cur.execute("""
            INSERT INTO users (id, institution_id, email, role, name, phone,
                               auth_status, first_login_completed, is_test_account, is_active,
                               created_at, updated_at)
            VALUES (%s, %s, %s, 'student', %s, %s,
                    'pending', FALSE, FALSE, TRUE, %s, %s)
            ON CONFLICT (id) DO NOTHING
        """, (user_id, INSTITUTION_ID, email, name, data.get("phone"), NOW, NOW))

        # Insert student profile
        cur.execute("""
            INSERT INTO student_profiles
                (user_id, roll_number, department_id, program_id, year,
                 enrollment_year, dob, gender, personal_email, father_name, father_phone,
                 permanent_address, admission_type, entrance_rank,
                 ssc_school, ssc_score, ssc_passout_year,
                 inter_college, inter_score, inter_passout_year,
                 diploma_college, diploma_score, diploma_passout_year,
                 btech_cgpa, backlogs_count, created_at, updated_at)
            VALUES (%s, %s, %s, %s, 4,
                    %s, %s, %s, %s, %s, %s,
                    %s, %s, %s,
                    %s, %s, %s,
                    %s, %s, %s,
                    %s, %s, %s,
                    %s, %s, %s, %s)
            ON CONFLICT (roll_number) DO NOTHING
        """, (
            user_id, rollno, dept_id, prog_id,
            enrollment_year,
            data.get("dob"), data.get("gender"), data.get("personal_email"),
            data.get("father_name"), data.get("father_phone"),
            data.get("permanent_address"), data.get("admission_type"), data.get("entrance_rank"),
            data.get("ssc_school"), data.get("ssc_score"), data.get("ssc_passout_year"),
            data.get("inter_college"), data.get("inter_score"), data.get("inter_passout_year"),
            data.get("diploma_college"), data.get("diploma_score"), data.get("diploma_passout_year"),
            data.get("btech_cgpa"), data.get("backlogs_count"),
            NOW, NOW,
        ))
        inserted += 1
    except Exception as e:
        errors.append((rollno, str(e).split("\n")[0]))

print(f"  ✓ Inserted {inserted} students (user + profile)")
if errors:
    print(f"  ✗ {len(errors)} errors:")
    for rn, err in errors[:15]:
        print(f"    {rn}: {err}")


# ═══════════════════════════════════════════════════════════════════════
# 3. VALIDATION
# ═══════════════════════════════════════════════════════════════════════
print("\n╔══════════════════════════════════════════════════════════════╗")
print("║  Running validation …                                      ║")
print("╚══════════════════════════════════════════════════════════════╝")

cur.execute("SELECT count(*) FROM users WHERE role='student' AND id LIKE '%%@mrcet.ac.in'")
total_users = cur.fetchone()[0]

cur.execute("SELECT count(*) FROM student_profiles sp JOIN users u ON u.id=sp.user_id WHERE u.id LIKE '%%@mrcet.ac.in'")
total_profiles = cur.fetchone()[0]

cur.execute("SELECT count(*) FROM student_profiles WHERE dob IS NOT NULL OR personal_email IS NOT NULL OR father_name IS NOT NULL")
with_extended = cur.fetchone()[0]

cur.execute("""
    SELECT COALESCE(d.code, 'NONE') as dept, count(*)
    FROM student_profiles sp
    JOIN users u ON u.id=sp.user_id
    LEFT JOIN departments d ON d.id=sp.department_id
    WHERE u.id LIKE '%%@mrcet.ac.in'
    GROUP BY d.code ORDER BY count(*) DESC
""")
dept_dist = cur.fetchall()

cur.execute("""
    SELECT COALESCE(sp.section_id, 'NULL'), count(*)
    FROM student_profiles sp JOIN users u ON u.id=sp.user_id
    WHERE u.id LIKE '%%@mrcet.ac.in'
    GROUP BY sp.section_id ORDER BY sp.section_id NULLS LAST
""")
section_dist = cur.fetchall()

# Check coverage
cur.execute("SELECT sp.roll_number FROM student_profiles sp JOIN users u ON u.id=sp.user_id WHERE u.id LIKE '%%@mrcet.ac.in' AND u.is_active=TRUE")
db_rolls = set(r[0].upper() for r in cur.fetchall())
excel_rolls = set(excel_students.keys())
matched = excel_rolls & db_rolls
still_missing = excel_rolls - db_rolls

cur.execute("SELECT count(*) FROM users WHERE role='student' AND name LIKE 'Student %%' AND is_active=TRUE AND id LIKE '%%@mrcet.ac.in'")
generic = cur.fetchone()[0]

conn.close()

coverage = len(matched) / len(excel_students) * 100

print(f"""
╔══════════════════════════════════════════════════════════════╗
║                   VALIDATION REPORT                        ║
╠══════════════════════════════════════════════════════════════╣
║  Excel students:               {len(excel_students):>5}                       ║
║  DB student users:             {total_users:>5}                       ║
║  DB student profiles:          {total_profiles:>5}                       ║
║  With extended data:           {with_extended:>5}                       ║
╠══════════════════════════════════════════════════════════════╣
║  Matched (Excel ∩ DB active):  {len(matched):>5}                       ║
║  Still missing from DB:        {len(still_missing):>5}                       ║
║  Generic names (active):       {generic:>5}                       ║
╠══════════════════════════════════════════════════════════════╣
║  Coverage:                     {coverage:>5.1f}%                      ║
╚══════════════════════════════════════════════════════════════╝
""")

print("Department distribution:")
for dept, cnt in dept_dist:
    print(f"  {dept:15s} {cnt:>5}")

print(f"\nSection distribution:")
for sec, cnt in section_dist:
    print(f"  {sec:25s} {cnt:>5}")

if still_missing:
    print(f"\nStill missing ({len(still_missing)}):")
    for rn in sorted(still_missing)[:10]:
        s = excel_students.get(rn, {})
        print(f"  {rn}: {s.get('name', 'N/A')} [{s.get('branch', 'N/A')}]")
    if len(still_missing) > 10:
        print(f"  ... and {len(still_missing) - 10} more")

print("\n✅ SYNC COMPLETE")
