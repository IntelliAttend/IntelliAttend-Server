#!/usr/bin/env python3
"""
Import historical attendance from Excel files into production database.

Reads attendance Excel files from Q7/ directory and generates SQL to create:
- Student profiles for II/III year sections (if missing)
- Attendance sessions for each period on each working day
- Attendance records (present/absent) for each student

Date range: July 8 - August 14, 2026 (32 working days)
- July: 21 working days (distributed from monthly totals)
- August: 11 working days (daily data from Excel)
"""

import hashlib
import os
import random
import subprocess
import sys
import tempfile
import uuid
from datetime import date, datetime, time, timedelta

import pandas as pd

# ── Configuration ──────────────────────────────────────────────────────────

Q7_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "Q7")

# ── Credentials are NEVER hardcoded ─────────────────────────────────────────
#
# This script previously embedded the production PostgreSQL password directly
# in the source (twice). A database credential in version control is a
# credential in every clone, every CI log, every backup of the repository, and
# every future fork of it. It is now read from the environment and the script
# refuses to run without it.
#
# Required environment:
#   PGPASSWORD                 (or INTELLIATTEND_DB_PASSWORD) — the database password
#
# Optional environment (defaults shown):
#   DEPLOY_HOST                default 68.183.83.100
#   DEPLOY_USER                default root
#   DEPLOY_SSH_OPTS            default "-o ConnectTimeout=15"
#   DB_NAME                    default intelliattend_school
#   DB_USER                    default intelliattend
#   DB_PORT                    default 5432
#
# The password that was previously committed here MUST be rotated in the
# database — removing it from the tree does not remove it from git history.
# See devops-reform/CHANGE_LOG.md §7 (P0 security follow-ups).
DB_PASSWORD = os.environ.get("PGPASSWORD") or os.environ.get("INTELLIATTEND_DB_PASSWORD")
if not DB_PASSWORD:
    raise SystemExit(
        "ERROR: PGPASSWORD (or INTELLIATTEND_DB_PASSWORD) is not set.\n"
        "       This script no longer hardcodes the database password.\n"
        "       Export it before running, e.g.:\n"
        "         PGPASSWORD=\"$(gh secret get POSTGRES_PASSWORD -R IntelliAttend/IntelliAttend-Server)\" \\\n"
        "           python scripts/import_historical_attendance.py"
    )

DEPLOY_HOST = os.environ.get("DEPLOY_HOST", "68.183.83.100")
DEPLOY_USER = os.environ.get("DEPLOY_USER", "root")
DEPLOY_SSH_OPTS = os.environ.get("DEPLOY_SSH_OPTS", "-o ConnectTimeout=15")
DB_NAME = os.environ.get("DB_NAME", "intelliattend_school")
DB_USER = os.environ.get("DB_USER", "intelliattend")
DB_PORT = os.environ.get("DB_PORT", "5432")

SSH_CMD = ["ssh", DEPLOY_SSH_OPTS, f"{DEPLOY_USER}@{DEPLOY_HOST}"]
PSQL_PREFIX = [
    f"PGPASSWORD={DB_PASSWORD}",
    "psql", "-h", "localhost", "-p", DB_PORT,
    "-U", DB_USER, "-d", DB_NAME,
    "-t", "-A", "-F", "|",
]

INSTITUTION_ID = "mrcet_001"

SECTION_MAP = {
    "IV-A": ("CSE-AIML-A_2026", "room_4210", 2026),
    "IV-B": ("CSE-AIML-B_2026", "room_4211", 2026),
    "IV-C": ("CSE-AIML-C_2026", "room_4213", 2026),
    "IV-D": ("CSE-AIML-D_2026", "room_4214", 2026),
    "IV-E": ("CSE-AIML-E_2026", "room_4215", 2026),
    "III-A": ("CSE-AIML-A_2028", "room_4108", 2028),
    "III-B": ("CSE-AIML-B_2028", "room_4109", 2028),
    "III-C": ("CSE-AIML-C_2028", "room_4115", 2028),
    "III-D": ("CSE-AIML-D_2028", "room_4110", 2028),
    "III-E": ("CSE-AIML-E_2028", "room_4112", 2028),
    "II-A": ("CSE-AIML-A_2029", "room_4002", 2029),
    "II-B": ("CSE-AIML-B_2029", "room_4113", 2029),
    "II-C": ("CSE-AIML-C_2029", "room_4114", 2029),
    "II-D": ("CSE-AIML-D_2029", "room_4101", 2029),
    "II-E": ("CSE-AIML-E_2029", "room_4103", 2029),
}

CLASSES_START = date(2026, 7, 8)
JULY_END = date(2026, 7, 31)
AUG_START = date(2026, 8, 1)
AUG_END = date(2026, 8, 14)
AUG_HOLIDAYS = {date(2026, 8, 2), date(2026, 8, 9), date(2026, 8, 10)}


# ── Helpers ────────────────────────────────────────────────────────────────

def roll_to_email(roll: str) -> str:
    return roll.strip().lower() + "@mrcet.ac.in"


def deterministic_absences(total_present: int, total_days: int, seed: int) -> list[bool]:
    """Returns list of bool: True=present, False=absent for each day."""
    rng = random.Random(seed)
    days = list(range(total_days))
    present_set = set(rng.sample(days, min(total_present, total_days)))
    return [i in present_set for i in range(total_days)]


def get_july_working_days() -> list[date]:
    days = []
    d = CLASSES_START
    while d <= JULY_END:
        if d.weekday() != 6:
            days.append(d)
        d += timedelta(days=1)
    return days


def get_august_working_days() -> list[date]:
    days = []
    d = AUG_START
    while d <= AUG_END:
        if d.weekday() != 6 and d not in AUG_HOLIDAYS:
            days.append(d)
        d += timedelta(days=1)
    return days


def esc(val) -> str:
    if val is None:
        return "NULL"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, float)):
        return str(val)
    if isinstance(val, (datetime, date)):
        return "'" + val.isoformat() + "'"
    if isinstance(val, time):
        return "'" + val.strftime("%H:%M:%S") + "'"
    return "'" + str(val).replace("'", "''") + "'"


# ── Excel parsing ──────────────────────────────────────────────────────────

def parse_excel(filepath: str, prefix: str) -> dict:
    section_id, room_id, batch_year = SECTION_MAP[prefix]
    df = pd.read_excel(filepath, sheet_name="Sheet1", header=None)

    header = df.iloc[1]
    aug_dates = []
    date_cols = {}
    for i in range(3, len(header)):
        val = header[i]
        if pd.notna(val):
            try:
                d = pd.Timestamp(val).date()
                if AUG_START <= d <= AUG_END:
                    aug_dates.append(d)
                    date_cols[i] = d
            except (ValueError, TypeError):
                pass

    last_date_col = max(date_cols.keys())
    aug_total_col = last_date_col + 1
    july_total_col = last_date_col + 2

    students = []
    for idx in range(2, len(df)):
        row = df.iloc[idx]
        roll = row[1]
        if pd.isna(roll):
            continue
        roll = str(roll).strip()
        name = str(row[2]).strip() if pd.notna(row[2]) else ""

        aug_days = {}
        for ci, d in date_cols.items():
            val = row[ci]
            if pd.isna(val) or str(val).strip().upper() == "AB":
                aug_days[d] = False
            else:
                aug_days[d] = True

        aug_total = int(row[aug_total_col]) if pd.notna(row[aug_total_col]) else 0
        july_total = int(row[july_total_col]) if pd.notna(row[july_total_col]) else 0

        students.append({
            "roll": roll, "name": name,
            "aug_days": aug_days,
            "aug_total": aug_total, "july_total": july_total,
        })

    return {
        "section_id": section_id, "room_id": room_id,
        "batch_year": batch_year, "students": students,
        "aug_dates": sorted(aug_dates),
    }


def parse_all() -> dict:
    data = {}
    for prefix in SECTION_MAP:
        for f in os.listdir(Q7_DIR):
            if f.startswith(prefix + " ") and f.endswith(".xlsx"):
                print(f"Parsing {f}...")
                data[prefix] = parse_excel(os.path.join(Q7_DIR, f), prefix)
                print(f"  {len(data[prefix]['students'])} students")
                break
    return data


# ── Database operations ────────────────────────────────────────────────────

def run_sql_on_server(sql: str, fetch: bool = False) -> str:
    """Execute SQL on the production server via SSH + psql."""
    import tempfile
    with tempfile.NamedTemporaryFile(mode='w', suffix='.sql', delete=False, dir='/tmp') as f:
        f.write(sql)
        local_tmp = f.name

    remote_tmp = f"/tmp/_import_{os.getpid()}.sql"
    try:
        # Copy SQL file to server
        subprocess.run(
            ["scp", DEPLOY_SSH_OPTS, local_tmp, f"{DEPLOY_USER}@{DEPLOY_HOST}:{remote_tmp}"],
            capture_output=True, text=True, timeout=30,
        )

        # Execute on server
        psql_cmd = (
            f"PGPASSWORD={DB_PASSWORD} psql -h localhost -p {DB_PORT} "
            f"-U {DB_USER} -d {DB_NAME}"
        )
        if fetch:
            psql_cmd += " -t -A -F '|'"
        psql_cmd += f" -f {remote_tmp}"

        result = subprocess.run(
            ["ssh", DEPLOY_SSH_OPTS, f"{DEPLOY_USER}@{DEPLOY_HOST}", psql_cmd],
            capture_output=True, text=True, timeout=300,
        )

        if result.returncode != 0:
            print(f"  SQL ERROR: {result.stderr[:500]}")
        return result.stdout
    finally:
        os.unlink(local_tmp)
        subprocess.run(
            ["ssh", DEPLOY_SSH_OPTS, f"{DEPLOY_USER}@{DEPLOY_HOST}", f"rm -f {remote_tmp}"],
            capture_output=True, timeout=10,
        )


def fetch_timetable_slots() -> dict:
    """Fetch all timetable slots grouped by section and day_of_week."""
    sql = """
    SELECT section_id, id, course_code, faculty_id, room_id, day_of_week,
           start_time, end_time, slot_definition_id
    FROM timetable_slots
    WHERE section_id LIKE 'CSE-AIML%'
    ORDER BY section_id, day_of_week, start_time;
    """
    result = run_sql_on_server(sql, fetch=True)

    slots = {}
    for line in result.strip().split("\n"):
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 9:
            continue

        section_id = parts[0]
        slot_id = int(parts[1])
        course_code = parts[2]
        faculty_id = parts[3]
        room_id = parts[4]
        dow = int(parts[5])
        start_t = datetime.strptime(parts[6], "%H:%M:%S").time()
        end_t = datetime.strptime(parts[7], "%H:%M:%S").time()
        sdid = int(parts[8]) if parts[8] and parts[8] != "None" else None

        slots.setdefault(section_id, {}).setdefault(dow, []).append({
            "id": slot_id, "course_code": course_code,
            "faculty_id": faculty_id, "room_id": room_id,
            "start_time": start_t, "end_time": end_t,
            "slot_definition_id": sdid,
        })

    return slots


def check_existing_students(section_id: str) -> set:
    """Get set of existing student user_ids for a section."""
    sql = f"SELECT user_id FROM student_profiles WHERE section_id = {esc(section_id)};"
    result = run_sql_on_server(sql, fetch=True)
    return {line.strip() for line in result.strip().split("\n") if line.strip()}


# ── Main import logic ──────────────────────────────────────────────────────

def main():
    print("=" * 60)
    print("Historical Attendance Import")
    print("=" * 60)
    print()

    all_data = parse_all()
    total_students = sum(len(d["students"]) for d in all_data.values())
    print(f"\nTotal students: {total_students}")
    print(f"July working days: {len(get_july_working_days())}")
    print(f"August working days: {len(get_august_working_days())}")

    july_days = get_july_working_days()
    aug_days = get_august_working_days()

    # Expected record counts
    total_sessions = 0
    total_records = 0
    for prefix, data in all_data.items():
        n_students = len(data["students"])
        n_aug = len(aug_days)
        n_jul = len(july_days)
        # Estimate ~5 sessions per day (varies by timetable)
        total_sessions += (n_aug + n_jul) * 5
        total_records += (n_aug + n_jul) * 5 * n_students

    print(f"\nEstimated records:")
    print(f"  Sessions: ~{total_sessions}")
    print(f"  Attendance records: ~{total_records}")

    print("\n" + "=" * 60)
    if "--yes" in sys.argv:
        print("Auto-confirming (--yes flag)")
    else:
        resp = input("Proceed with import? (yes/no): ").strip().lower()
        if resp != "yes":
            print("Aborted.")
            return

    # Step 1: Fetch timetable slots
    print("\nFetching timetable slots from database...")
    slots_by_section = fetch_timetable_slots()
    print(f"  Found slots for {len(slots_by_section)} sections")

    # Step 2: Delete existing attendance
    print("\nDeleting existing attendance (July 8 - August 14)...")
    delete_sql = """
    DELETE FROM attendance_records WHERE session_id IN (
        SELECT id FROM attendance_sessions
        WHERE started_at >= '2026-07-08' AND started_at < '2026-08-15'
    );
    DELETE FROM attendance_sessions
    WHERE started_at >= '2026-07-08' AND started_at < '2026-08-15';
    """
    run_sql_on_server(delete_sql)

    # Step 3: Create missing students
    print("\nCreating missing students for II/III year...")
    for prefix, data in all_data.items():
        if data["batch_year"] >= 2026:
            continue

        existing = check_existing_students(data["section_id"])
        created = 0
        for student in data["students"]:
            email = roll_to_email(student["roll"])
            if email in existing:
                continue

            year = 2 if data["batch_year"] == 2029 else 3
            sql = (
                f"INSERT INTO users (id, institution_id, email, role, name, is_active, auth_status, created_at, updated_at) "
                f"VALUES ({esc(email)}, {esc(INSTITUTION_ID)}, {esc(email)}, 'student', {esc(student['name'])}, true, 'active', NOW(), NOW()) "
                f"ON CONFLICT (id) DO NOTHING;\n"
                f"INSERT INTO student_profiles (user_id, roll_number, section_id, department_id, program_id, year, enrollment_year, created_at, updated_at) "
                f"VALUES ({esc(email)}, {esc(student['roll'])}, {esc(data['section_id'])}, 'CSE', 'AIML', {year}, {data['batch_year']}, NOW(), NOW()) "
                f"ON CONFLICT (user_id) DO NOTHING;"
            )
            run_sql_on_server(sql)
            created += 1

        print(f"  {prefix}: {created} new students")

    # Step 4: Create sessions and records
    print("\nCreating attendance sessions and records...")

    session_count = 0
    record_count = 0

    for prefix, data in all_data.items():
        section_id = data["section_id"]
        room_id = data["room_id"]
        students = data["students"]

        section_slots = slots_by_section.get(section_id, {})
        if not section_slots:
            print(f"  WARNING: No timetable for {section_id}, skipping")
            continue

        # August: daily data
        print(f"  {prefix}: August ({len(aug_days)} days)...")
        for day in aug_days:
            dow = day.isoweekday()
            day_slots = section_slots.get(dow, [])
            if not day_slots:
                continue

            sql_lines = []
            for slot in day_slots:
                sid = uuid.uuid4().hex[:12]
                started = datetime.combine(day, slot["start_time"])
                ended = datetime.combine(day, slot["end_time"])

                sql_lines.append(
                    f"INSERT INTO attendance_sessions "
                    f"(id, course_code, section_id, faculty_id, room_id, slot_id, "
                    f"session_type, status, started_at, ended_at, attendance_finalized, created_at, updated_at) "
                    f"VALUES ({esc(sid)}, {esc(slot['course_code'])}, {esc(section_id)}, "
                    f"{esc(slot['faculty_id'])}, {esc(slot['room_id'])}, {slot['id']}, "
                    f"'regular', 'CLOSED', {esc(started)}, {esc(ended)}, true, NOW(), NOW());"
                )
                session_count += 1

                for s in students:
                    present = s["aug_days"].get(day, False)
                    status = "present" if present else "absent"
                    sql_lines.append(
                        f"INSERT INTO attendance_records (session_id, student_id, status, created_at) "
                        f"VALUES ({esc(sid)}, {esc(roll_to_email(s['roll']))}, {esc(status)}, NOW());"
                    )
                    record_count += 1

            run_sql_on_server("\n".join(sql_lines))

        # July: distributed
        print(f"  {prefix}: July ({len(july_days)} days, distributed)...")
        for day_idx, day in enumerate(july_days):
            dow = day.isoweekday()
            day_slots = section_slots.get(dow, [])
            if not day_slots:
                continue

            sql_lines = []
            for slot in day_slots:
                sid = uuid.uuid4().hex[:12]
                started = datetime.combine(day, slot["start_time"])
                ended = datetime.combine(day, slot["end_time"])

                sql_lines.append(
                    f"INSERT INTO attendance_sessions "
                    f"(id, course_code, section_id, faculty_id, room_id, slot_id, "
                    f"session_type, status, started_at, ended_at, attendance_finalized, created_at, updated_at) "
                    f"VALUES ({esc(sid)}, {esc(slot['course_code'])}, {esc(section_id)}, "
                    f"{esc(slot['faculty_id'])}, {esc(slot['room_id'])}, {slot['id']}, "
                    f"'regular', 'CLOSED', {esc(started)}, {esc(ended)}, true, NOW(), NOW());"
                )
                session_count += 1

                for s in students:
                    seed = deterministic_seed(s["roll"])
                    present_days = deterministic_absences(s["july_total"], len(july_days), seed)
                    present = present_days[day_idx]
                    status = "present" if present else "absent"
                    sql_lines.append(
                        f"INSERT INTO attendance_records (session_id, student_id, status, created_at) "
                        f"VALUES ({esc(sid)}, {esc(roll_to_email(s['roll']))}, {esc(status)}, NOW());"
                    )
                    record_count += 1

            run_sql_on_server("\n".join(sql_lines))

    print(f"\n  Total sessions created: {session_count}")
    print(f"  Total records created: {record_count}")

    # Step 5: Verify
    print("\n" + "=" * 60)
    print("Verification:")
    verify_queries = [
        ("Sessions by section",
         "SELECT section_id, count(*) FROM attendance_sessions "
         "WHERE started_at >= '2026-07-08' AND started_at < '2026-08-15' "
         "GROUP BY section_id ORDER BY section_id;"),
        ("Records by status",
         "SELECT ar.status, count(*) FROM attendance_records ar "
         "JOIN attendance_sessions s ON ar.session_id = s.id "
         "WHERE s.started_at >= '2026-07-08' AND s.started_at < '2026-08-15' "
         "GROUP BY ar.status;"),
    ]
    for label, q in verify_queries:
        print(f"\n  {label}:")
        result = run_sql_on_server(q, fetch=True)
        for line in result.strip().split("\n"):
            if line.strip():
                print(f"    {line.strip()}")

    print("\nDone!")


def deterministic_seed(roll: str) -> int:
    return int(hashlib.md5(roll.encode()).hexdigest()[:8], 16)


if __name__ == "__main__":
    main()
