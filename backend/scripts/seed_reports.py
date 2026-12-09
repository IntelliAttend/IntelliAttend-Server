"""Seed the report catalogue.

The point of the report engine is that a report is data. This file is that
data: the reports a school actually asks for, across the modules we have
shipped.

Run with:
    python -m scripts.seed_reports
"""

from __future__ import annotations

import asyncio
import logging

from app.core.database import get_session_factory
from app.core.report_engine import ReportEngine
from app.core.tenancy.context import tenant_scope

logger = logging.getLogger(__name__)


# code -> (name, entity, module_code, description, columns)
REPORTS: dict[str, dict] = {
    "student.roster": {
        "name": "Student roster",
        "entity": "student",
        "module_code": "attendance_core",
        "description": "Every student, with their class and roll number.",
        "columns": [
            {"column_key": "roll_number", "label": "Roll No", "source_field": "roll_number", "data_type": "string", "width": 110},
            {"column_key": "year", "label": "Year", "source_field": "year", "data_type": "int", "width": 70},
            {"column_key": "enrollment_year", "label": "Joined", "source_field": "enrollment_year", "data_type": "int", "width": 80},
            {"column_key": "section_id", "label": "Section", "source_field": "section_id", "data_type": "string", "width": 110},
            {"column_key": "dob", "label": "Date of Birth", "source_field": "dob", "data_type": "date", "width": 120},
            {"column_key": "gender", "label": "Gender", "source_field": "gender", "data_type": "string", "width": 80},
        ],
    },
    "admission.register": {
        "name": "Admission register",
        "entity": "admission",
        "module_code": "attendance_core",
        "description": "Every admission with its number, student and placement.",
        "columns": [
            {"column_key": "application_no", "label": "Application No", "source_field": "application_no", "data_type": "string", "width": 140},
            {"column_key": "admission_no", "label": "Admission No", "source_field": "admission_no", "data_type": "string", "width": 140},
            {"column_key": "student_name", "label": "Student", "source_field": "student_name", "data_type": "string", "width": 180},
            {"column_key": "guardian_name", "label": "Guardian", "source_field": "guardian_name", "data_type": "string", "width": 160},
            {"column_key": "guardian_phone", "label": "Guardian Phone", "source_field": "guardian_phone", "data_type": "string", "width": 130},
            {"column_key": "section_id", "label": "Section", "source_field": "section_id", "data_type": "string", "width": 110},
            {"column_key": "source", "label": "Source", "source_field": "source", "data_type": "string", "width": 110},
            {"column_key": "state", "label": "State", "source_field": "state", "data_type": "string", "width": 110},
            {"column_key": "created_at", "label": "Applied On", "source_field": "created_at", "data_type": "date", "width": 120},
        ],
    },
    "fee.receipts": {
        "name": "Fee receipts",
        "entity": "fee_receipt",
        "module_code": "fees",
        "description": "Every fee receipt, with the amount collected.",
        "columns": [
            {"column_key": "number", "label": "Receipt No", "source_field": "number", "data_type": "string", "width": 140},
            {"column_key": "student_id", "label": "Student", "source_field": "student_id", "data_type": "string", "width": 220},
            {"column_key": "amount", "label": "Amount", "source_field": "amount", "data_type": "float", "width": 110, "is_total": True},
            {"column_key": "mode", "label": "Mode", "source_field": "mode", "data_type": "string", "width": 90},
            {"column_key": "period_label", "label": "Period", "source_field": "period_label", "data_type": "string", "width": 130},
            {"column_key": "received_from", "label": "Received From", "source_field": "received_from", "data_type": "string", "width": 160},
            {"column_key": "received_at", "label": "Received On", "source_field": "received_at", "data_type": "date", "width": 120},
        ],
    },
    "fee.agreements": {
        "name": "Fee agreements",
        "entity": "fee_agreement",
        "module_code": "fees",
        "description": "What each student was agreed to pay.",
        "columns": [
            {"column_key": "student_id", "label": "Student", "source_field": "student_id", "data_type": "string", "width": 220},
            {"column_key": "academic_year", "label": "Year", "source_field": "academic_year", "data_type": "string", "width": 90},
            {"column_key": "agreed_total", "label": "Agreed", "source_field": "agreed_total", "data_type": "float", "width": 110, "is_total": True},
            {"column_key": "status", "label": "Status", "source_field": "status", "data_type": "string", "width": 100},
            {"column_key": "agreed_at", "label": "Agreed On", "source_field": "agreed_at", "data_type": "date", "width": 120},
        ],
    },
    "exam.registrations": {
        "name": "Examination candidates",
        "entity": "exam_registration",
        "module_code": "examinations",
        "description": "Who is sitting each exam.",
        "columns": [
            {"column_key": "roll_number", "label": "Roll No", "source_field": "roll_number", "data_type": "string", "width": 110},
            {"column_key": "student_id", "label": "Student", "source_field": "student_id", "data_type": "string", "width": 220},
            {"column_key": "is_absent", "label": "Absent", "source_field": "is_absent", "data_type": "bool", "width": 80},
            {"column_key": "absent_reason", "label": "Absent Reason", "source_field": "absent_reason", "data_type": "string", "width": 160},
        ],
    },
    "exit.register": {
        "name": "Transfer certificate register",
        "entity": "exit_request",
        "module_code": "attendance_core",
        "description": "Every student who left, and where the request stands.",
        "columns": [
            {"column_key": "student_id", "label": "Student", "source_field": "student_id", "data_type": "string", "width": 220},
            {"column_key": "status", "label": "Status", "source_field": "status", "data_type": "string", "width": 110},
            {"column_key": "last_day", "label": "Last Day", "source_field": "last_day", "data_type": "date", "width": 110},
            {"column_key": "destination", "label": "Destination", "source_field": "destination", "data_type": "string", "width": 160},
            {"column_key": "requested_at", "label": "Requested On", "source_field": "requested_at", "data_type": "date", "width": 120},
        ],
    },
    "alumni.directory": {
        "name": "Alumni directory",
        "entity": "alumni",
        "module_code": "attendance_core",
        "description": "Everyone who has left us, and when.",
        "columns": [
            {"column_key": "full_name", "label": "Name", "source_field": "full_name", "data_type": "string", "width": 180},
            {"column_key": "roll_number", "label": "Roll No", "source_field": "roll_number", "data_type": "string", "width": 110},
            {"column_key": "batch_year", "label": "Batch", "source_field": "batch_year", "data_type": "int", "width": 80},
            {"column_key": "left_on", "label": "Left On", "source_field": "left_on", "data_type": "date", "width": 110},
            {"column_key": "destination", "label": "Destination", "source_field": "destination", "data_type": "string", "width": 160},
        ],
    },
    "discipline.records": {
        "name": "Discipline records",
        "entity": "discipline_record",
        "module_code": "attendance_core",
        "description": "What students did, and what the school decided.",
        "columns": [
            {"column_key": "student_id", "label": "Student", "source_field": "student_id", "data_type": "string", "width": 220},
            {"column_key": "type_code", "label": "Type", "source_field": "type_code", "data_type": "string", "width": 110},
            {"column_key": "status", "label": "Status", "source_field": "status", "data_type": "string", "width": 100},
            {"column_key": "details", "label": "Details", "source_field": "details", "data_type": "string", "width": 220},
            {"column_key": "occurred_on", "label": "Occurred On", "source_field": "occurred_on", "data_type": "date", "width": 110},
        ],
    },
    "withdrawal.register": {
        "name": "Withdrawal register",
        "entity": "student_withdrawal",
        "module_code": "attendance_core",
        "description": "Students who left without a transfer certificate.",
        "columns": [
            {"column_key": "student_id", "label": "Student", "source_field": "student_id", "data_type": "string", "width": 220},
            {"column_key": "category", "label": "Category", "source_field": "category", "data_type": "string", "width": 120},
            {"column_key": "status", "label": "Status", "source_field": "status", "data_type": "string", "width": 100},
            {"column_key": "reason", "label": "Reason", "source_field": "reason", "data_type": "string", "width": 200},
            {"column_key": "last_day", "label": "Last Day", "source_field": "last_day", "data_type": "date", "width": 110},
        ],
    },
    "messaging.sms": {
        "name": "SMS delivery log",
        "entity": "sms_message",
        "module_code": "attendance_core",
        "description": "Every SMS attempted, and what happened to it.",
        "columns": [
            {"column_key": "phone", "label": "Phone", "source_field": "phone", "data_type": "string", "width": 130},
            {"column_key": "body", "label": "Message", "source_field": "body", "data_type": "string", "width": 240},
            {"column_key": "status", "label": "Status", "source_field": "status", "data_type": "string", "width": 110},
            {"column_key": "event", "label": "Event", "source_field": "event", "data_type": "string", "width": 140},
            {"column_key": "campaign_id", "label": "Campaign", "source_field": "campaign_id", "data_type": "string", "width": 120},
            {"column_key": "sent_at", "label": "Sent On", "source_field": "sent_at", "data_type": "date", "width": 120},
        ],
    },
    "faculty.list": {
        "name": "Faculty list",
        "entity": "faculty",
        "module_code": "attendance_core",
        "description": "Every member of staff.",
        "columns": [
            {"column_key": "id", "label": "Faculty ID", "source_field": "id", "data_type": "string", "width": 150},
            {"column_key": "department_id", "label": "Department", "source_field": "department_id", "data_type": "string", "width": 120},
            {"column_key": "designation_id", "label": "Designation", "source_field": "designation_id", "data_type": "string", "width": 120},
        ],
    },
    "leaves.register": {
        "name": "Leave register",
        "entity": "leave_request",
        "module_code": "attendance_core",
        "description": "Every leave request and its decision.",
        "columns": [
            {"column_key": "applicant_type", "label": "Applicant", "source_field": "applicant_type", "data_type": "string", "width": 100},
            {"column_key": "leave_type", "label": "Type", "source_field": "leave_type", "data_type": "string", "width": 90},
            {"column_key": "from_date", "label": "From", "source_field": "from_date", "data_type": "date", "width": 110},
            {"column_key": "to_date", "label": "To", "source_field": "to_date", "data_type": "date", "width": 110},
            {"column_key": "days", "label": "Days", "source_field": "days", "data_type": "int", "width": 70, "is_total": True},
            {"column_key": "status", "label": "Status", "source_field": "status", "data_type": "string", "width": 100},
        ],
    },
    "sections.list": {
        "name": "Section list",
        "entity": "section",
        "module_code": "attendance_core",
        "description": "Every class and who runs it.",
        "columns": [
            {"column_key": "name", "label": "Section", "source_field": "name", "data_type": "string", "width": 140},
            {"column_key": "program_id", "label": "Programme", "source_field": "program_id", "data_type": "string", "width": 120},
            {"column_key": "academic_year", "label": "Year", "source_field": "academic_year", "data_type": "string", "width": 100},
            {"column_key": "semester", "label": "Semester", "source_field": "semester", "data_type": "string", "width": 100},
        ],
    },
    "transport.buses": {
        "name": "Bus fleet",
        "entity": "bus_device",
        "module_code": "transport",
        "description": "Every bus device and its state.",
        "columns": [
            {"column_key": "device_uid", "label": "Device", "source_field": "device_uid", "data_type": "string", "width": 160},
            {"column_key": "status", "label": "Status", "source_field": "status", "data_type": "string", "width": 100},
            {"column_key": "campus_id", "label": "Campus", "source_field": "campus_id", "data_type": "string", "width": 110},
        ],
    },
    "exam.marks": {
        "name": "Exam marks",
        "entity": "exam_mark",
        "module_code": "examinations",
        "description": "Every mark entered, with its grade.",
        "columns": [
            {"column_key": "registration_id", "label": "Registration", "source_field": "registration_id", "data_type": "string", "width": 180},
            {"column_key": "exam_subject_id", "label": "Subject", "source_field": "exam_subject_id", "data_type": "string", "width": 160},
            {"column_key": "marks_obtained", "label": "Marks", "source_field": "marks_obtained", "data_type": "float", "width": 90, "is_total": True},
            {"column_key": "grade", "label": "Grade", "source_field": "grade", "data_type": "string", "width": 90},
            {"column_key": "remarks", "label": "Remarks", "source_field": "remarks", "data_type": "string", "width": 160},
        ],
    },
    "attendance.record": {
        "name": "Attendance records",
        "entity": "attendance_record",
        "module_code": "attendance_core",
        "description": "Raw attendance marks, with the status per session.",
        "columns": [
            {"column_key": "student_id", "label": "Student", "source_field": "student_id", "data_type": "string", "width": 220},
            {"column_key": "session_id", "label": "Session", "source_field": "session_id", "data_type": "string", "width": 180},
            {"column_key": "status", "label": "Status", "source_field": "status", "data_type": "string", "width": 100},
            {"column_key": "marked_at", "label": "Marked At", "source_field": "marked_at", "data_type": "date", "width": 130},
        ],
    },
}


async def seed() -> int:
    """Define every report in the catalogue. Idempotent."""
    created = 0
    factory = get_session_factory()
    async with factory() as session:
        for code, spec in REPORTS.items():
            await ReportEngine.define_report(
                code=code,
                name=spec["name"],
                entity=spec["entity"],
                columns=spec["columns"],
                description=spec.get("description"),
                module_code=spec.get("module_code", "admin_console"),
                session=session,
            )
            created += 1
        await session.commit()
    return created


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    from scripts._seed_support import run, seed_campus

    with tenant_scope(seed_campus()):
        count = run(seed())
    print(f"report catalogue seeded: {count} reports")


if __name__ == "__main__":
    main()
