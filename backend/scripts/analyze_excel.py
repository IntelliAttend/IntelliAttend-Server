#!/usr/bin/env python3
"""
Comprehensive comparison between Excel master data and PostgreSQL database.
Produces a detailed report of matches, mismatches, and missing records.
"""
import openpyxl
import psycopg2
import json
from collections import defaultdict, Counter

EXCEL_PATH = "/Users/balaseetharamanjaneyulu/Dev/IntelliAttend /TOTAL DATABASE B.TECH 2027 PASSING OUT BATCH UPTO 3_2(1482).xlsx"
DB_CONN = "host=localhost dbname=intelliattend_school user=intelliattend password=intelliattend_dev"

# ─────────────────────────────────────────────────────────────────
# 1. READ EXCEL DATA
# ─────────────────────────────────────────────────────────────────
print("="*100)
print("STEP 1: READING EXCEL DATA")
print("="*100)

wb = openpyxl.load_workbook(EXCEL_PATH, data_only=True)

# Sheet1: main data, headers at row 7, data starts at row 8
ws1 = wb['Sheet1']
HEADER_ROW = 7
DATA_START = 8

headers_s1 = [ws1.cell(row=HEADER_ROW, column=c).value for c in range(1, ws1.max_column + 1)]
print(f"Sheet1 headers: {headers_s1}")

# Column mapping (1-indexed):
#  1: S.NO
#  2: ROLLNO
#  3: STUDENT NAME
#  4: BRANCH
#  5: FIRST NAME
#  6: MIDDLE NAME
#  7: LAST NAME
#  8: EMAIL
#  9: PHONE
# 10: DOB
# 11: GENDER

excel_students = {}
for row_idx in range(DATA_START, ws1.max_row + 1):
    sno = ws1.cell(row=row_idx, column=1).value
    rollno = ws1.cell(row=row_idx, column=2).value
    if rollno is None or str(rollno).strip() == '' or str(rollno).strip() == 'ROLLNO':
        continue
    rollno = str(rollno).strip().upper()
    
    name = ws1.cell(row=row_idx, column=3).value
    name = str(name).strip() if name else None
    
    branch = ws1.cell(row=row_idx, column=4).value
    branch = str(branch).strip().upper() if branch else None
    
    first_name = ws1.cell(row=row_idx, column=5).value
    first_name = str(first_name).strip() if first_name else None
    
    middle_name = ws1.cell(row=row_idx, column=6).value
    middle_name = str(middle_name).strip() if middle_name else None
    
    last_name = ws1.cell(row=row_idx, column=7).value
    last_name = str(last_name).strip() if last_name else None
    
    email = ws1.cell(row=row_idx, column=8).value
    email = str(email).strip() if email else None
    
    phone = ws1.cell(row=row_idx, column=9).value
    phone = str(phone).strip() if phone else None
    
    dob = ws1.cell(row=row_idx, column=10).value
    
    gender = ws1.cell(row=row_idx, column=11).value
    gender = str(gender).strip().upper() if gender else None
    
    excel_students[rollno] = {
        'sno': sno,
        'row': row_idx,
        'rollno': rollno,
        'name': name,
        'branch': branch,
        'first_name': first_name,
        'middle_name': middle_name,
        'last_name': last_name,
        'email': email,
        'phone': phone,
        'dob': dob,
        'gender': gender,
    }

# Sheet2: supplemental students (no header row, data starts at row 1)
ws2 = wb['Sheet2']
sheet2_students = {}
for row_idx in range(1, ws2.max_row + 1):
    rollno = ws2.cell(row=row_idx, column=1).value
    if rollno is None or str(rollno).strip() == '':
        continue
    rollno = str(rollno).strip().upper()
    
    name = ws2.cell(row=row_idx, column=2).value
    name = str(name).strip() if name else None
    
    branch = ws2.cell(row=row_idx, column=3).value
    branch = str(branch).strip().upper().replace(' - ', '-').replace('CSE - AIML', 'CSE AIML').replace('CSE-AIML', 'CSE AIML') if branch else None
    
    email = ws2.cell(row=row_idx, column=7).value
    email = str(email).strip() if email else None
    
    phone = ws2.cell(row=row_idx, column=8).value
    phone = str(phone).strip() if phone else None
    
    sheet2_students[rollno] = {
        'rollno': rollno,
        'name': name,
        'branch': branch,
        'email': email,
        'phone': phone,
        'row': row_idx,
        'sheet': 'Sheet2',
    }

wb.close()

# Merge: Sheet2 students that are NOT in Sheet1
for rn, data in sheet2_students.items():
    if rn not in excel_students:
        excel_students[rn] = data

print(f"\nTotal unique students in Excel (Sheet1 + Sheet2): {len(excel_students)}")
print(f"  Sheet1 only: {len([r for r in excel_students if excel_students[r].get('sheet') != 'Sheet2'])}")
print(f"  Sheet2 only (extras): {len([r for r in excel_students if excel_students[r].get('sheet') == 'Sheet2'])}")

# Branch distribution
branch_dist = Counter(s.get('branch') for s in excel_students.values())
print(f"\nExcel branch distribution:")
for b, c in sorted(branch_dist.items(), key=lambda x: -x[1]):
    print(f"  {b}: {c}")

# ─────────────────────────────────────────────────────────────────
# 2. READ DATABASE DATA
# ─────────────────────────────────────────────────────────────────
print(f"\n{'='*100}")
print("STEP 2: READING DATABASE DATA")
print("="*100)

conn = psycopg2.connect(DB_CONN)
cur = conn.cursor()

# Get all real student users (exclude test accounts)
cur.execute("""
    SELECT u.id, u.name, u.email, u.role, u.phone, u.is_active, u.is_test_account,
           sp.roll_number, sp.section_id, sp.department_id, sp.program_id, sp.year, sp.enrollment_year
    FROM users u
    LEFT JOIN student_profiles sp ON u.id = sp.user_id
    WHERE u.role = 'student'
      AND u.id NOT LIKE 'c_stu_%'
      AND u.id NOT LIKE 'stress_%'
      AND u.id NOT LIKE 'debug_%'
      AND u.id NOT LIKE 'test_%'
      AND u.id NOT LIKE 'e2e_%'
      AND u.id NOT LIKE 'g2_%'
      AND u.id NOT LIKE 'g3_%'
    ORDER BY sp.roll_number NULLS LAST
""")

db_students = {}
db_by_email = {}
for row in cur.fetchall():
    user_id, name, email, role, phone, is_active, is_test, roll_number, section_id, dept_id, prog_id, year, enroll_year = row
    record = {
        'user_id': user_id,
        'name': name,
        'email': email,
        'phone': phone,
        'is_active': is_active,
        'is_test': is_test,
        'roll_number': roll_number,
        'section_id': section_id,
        'department_id': dept_id,
        'program_id': prog_id,
        'year': year,
        'enrollment_year': enroll_year,
    }
    if roll_number:
        db_students[roll_number.upper()] = record
    db_by_email[email.lower() if email else ''] = record

# Get sections
cur.execute("SELECT id, name, academic_year, semester, program_id FROM sections ORDER BY id")
db_sections = {row[0]: {'name': row[1], 'academic_year': row[2], 'semester': row[3], 'program_id': row[4]} for row in cur.fetchall()}

# Get departments
cur.execute("SELECT id, name, code FROM departments ORDER BY id")
db_departments = {row[0]: {'name': row[1], 'code': row[2]} for row in cur.fetchall()}

# Get programs
cur.execute("SELECT id, name, code, department_id FROM programs ORDER BY id")
db_programs = {row[0]: {'name': row[1], 'code': row[2], 'department_id': row[3]} for row in cur.fetchall()}

conn.close()

print(f"Real students in DB (by roll_number): {len(db_students)}")
print(f"Real students in DB (by email): {len(db_by_email)}")
print(f"\nSections: {json.dumps(db_sections, indent=2)}")
print(f"\nDepartments: {json.dumps(db_departments, indent=2)}")
print(f"\nPrograms: {json.dumps(db_programs, indent=2)}")

# Section distribution 
section_dist = Counter(s.get('section_id') for s in db_students.values())
print(f"\nDB section distribution:")
for s, c in sorted(section_dist.items(), key=lambda x: str(x[0])):
    print(f"  {s}: {c}")

# ─────────────────────────────────────────────────────────────────
# 3. COMPARISON
# ─────────────────────────────────────────────────────────────────
print(f"\n{'='*100}")
print("STEP 3: COMPARISON RESULTS")
print("="*100)

excel_rolls = set(excel_students.keys())
db_rolls = set(db_students.keys())

in_both = excel_rolls & db_rolls
in_excel_only = excel_rolls - db_rolls
in_db_only = db_rolls - excel_rolls

print(f"\n--- Overlap Summary ---")
print(f"  Students in BOTH Excel and DB: {len(in_both)}")
print(f"  Students in Excel ONLY (missing from DB): {len(in_excel_only)}")
print(f"  Students in DB ONLY (not in Excel): {len(in_db_only)}")

# ─────────────────────────────────────────────────────────────────
# 3A: STUDENTS MISSING FROM DB (in Excel, not in DB)
# ─────────────────────────────────────────────────────────────────
print(f"\n{'='*100}")
print(f"3A: STUDENTS MISSING FROM DATABASE ({len(in_excel_only)} students)")
print("="*100)

missing_by_branch = defaultdict(list)
for rn in sorted(in_excel_only):
    student = excel_students[rn]
    branch = student.get('branch', 'UNKNOWN')
    missing_by_branch[branch].append(student)

for branch in sorted(missing_by_branch.keys()):
    students = missing_by_branch[branch]
    print(f"\n  Branch: {branch} ({len(students)} missing)")
    for s in students[:10]:  # Show first 10
        print(f"    {s['rollno']}: {s.get('name', 'N/A')} | email: {s.get('email', 'N/A')}")
    if len(students) > 10:
        print(f"    ... and {len(students) - 10} more")

# ─────────────────────────────────────────────────────────────────
# 3B: STUDENTS IN DB BUT NOT IN EXCEL
# ─────────────────────────────────────────────────────────────────
print(f"\n{'='*100}")
print(f"3B: STUDENTS IN DB BUT NOT IN EXCEL ({len(in_db_only)} students)")
print("="*100)
for rn in sorted(in_db_only):
    s = db_students[rn]
    print(f"  {rn}: {s['name']} | email: {s['email']} | section: {s['section_id']}")

# ─────────────────────────────────────────────────────────────────
# 3C: DATA MISMATCHES (students in both but with different data)
# ─────────────────────────────────────────────────────────────────
print(f"\n{'='*100}")
print(f"3C: DATA MISMATCHES (checking {len(in_both)} matched students)")
print("="*100)

name_mismatches = []
email_mismatches = []

for rn in sorted(in_both):
    excel = excel_students[rn]
    db = db_students[rn]
    
    # Compare name
    excel_name = (excel.get('name') or '').strip().upper()
    db_name = (db.get('name') or '').strip().upper()
    
    if excel_name and db_name and excel_name != db_name:
        # Check if it's a generic "Student XXXX" name in DB
        if db_name.startswith('STUDENT '):
            name_mismatches.append({
                'roll': rn,
                'excel_name': excel.get('name'),
                'db_name': db.get('name'),
                'type': 'GENERIC_NAME'
            })
        else:
            name_mismatches.append({
                'roll': rn,
                'excel_name': excel.get('name'),
                'db_name': db.get('name'),
                'type': 'NAME_DIFFERENT'
            })
    
    # Compare email
    excel_email = (excel.get('email') or '').strip().lower()
    db_email = (db.get('email') or '').strip().lower()
    expected_email = f"{rn.lower()}@mrcet.ac.in"
    
    if db_email != expected_email:
        email_mismatches.append({
            'roll': rn,
            'excel_email': excel_email,
            'db_email': db_email,
            'expected': expected_email,
        })

print(f"\n  Name mismatches: {len(name_mismatches)}")
for m in name_mismatches[:30]:
    print(f"    [{m['type']}] {m['roll']}: Excel='{m['excel_name']}' vs DB='{m['db_name']}'")
if len(name_mismatches) > 30:
    print(f"    ... and {len(name_mismatches) - 30} more")

print(f"\n  Email mismatches: {len(email_mismatches)}")
for m in email_mismatches[:20]:
    print(f"    {m['roll']}: Excel='{m['excel_email']}' | DB='{m['db_email']}' | Expected='{m['expected']}'")

# ─────────────────────────────────────────────────────────────────
# 3D: Section assignment analysis
# ─────────────────────────────────────────────────────────────────
print(f"\n{'='*100}")
print("3D: SECTION ASSIGNMENT ANALYSIS")
print("="*100)

# Only CSE AIML students are currently in the DB  
# Check if section assignments make sense
null_section = []
for rn in sorted(in_both):
    db = db_students[rn]
    if not db['section_id']:
        null_section.append(rn)

print(f"  Students in DB with NULL section_id: {len(null_section)}")
if null_section:
    for rn in null_section[:20]:
        print(f"    {rn}: {db_students[rn]['name']}")

# ─────────────────────────────────────────────────────────────────
# SUMMARY
# ─────────────────────────────────────────────────────────────────
print(f"\n{'='*100}")
print("FINAL SUMMARY")
print("="*100)
print(f"""
Excel Total Students:         {len(excel_students)}
DB Total Real Students:       {len(db_students)}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Matched (in both):            {len(in_both)}
Missing from DB:              {len(in_excel_only)}
Extra in DB (not in Excel):   {len(in_db_only)}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Name mismatches:              {len(name_mismatches)}
  - Generic names:            {len([m for m in name_mismatches if m['type'] == 'GENERIC_NAME'])}
  - Different names:          {len([m for m in name_mismatches if m['type'] == 'NAME_DIFFERENT'])}
Email format issues:          {len(email_mismatches)}
NULL section assignments:     {len(null_section)}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━
DB Coverage:                  {len(in_both) / len(excel_students) * 100:.1f}%
""")

# Missing by branch breakdown
print("Missing from DB by branch:")
for branch in sorted(missing_by_branch.keys()):
    print(f"  {branch}: {len(missing_by_branch[branch])}")
