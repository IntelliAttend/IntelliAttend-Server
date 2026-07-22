"""Extend student_profiles with comprehensive student data fields.

Adds personal info (DOB, gender, personal email), guardian info (father
name/phone, address), admission details (type, entrance rank), academic
history (SSC, 12th, diploma), and B.Tech performance metrics (CGPA,
backlogs). All columns nullable — existing rows unaffected.

Revision ID: 0022
Revises: 0021
Create Date: 2026-07-10
"""

from alembic import op
import sqlalchemy as sa


revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None

_NEW_COLUMNS = [
    # ── Personal info ──────────────────────────────────────────
    ("dob", sa.Date(), {}),
    ("gender", sa.String(10), {}),
    ("personal_email", sa.String(255), {}),
    # ── Guardian info ──────────────────────────────────────────
    ("father_name", sa.String(150), {}),
    ("father_phone", sa.String(20), {}),
    ("permanent_address", sa.Text(), {}),
    # ── Admission info ─────────────────────────────────────────
    ("admission_type", sa.String(30), {}),
    ("entrance_rank", sa.Integer(), {}),
    # ── SSC (10th) ─────────────────────────────────────────────
    ("ssc_school", sa.String(250), {}),
    ("ssc_score", sa.Float(), {}),
    ("ssc_passout_year", sa.SmallInteger(), {}),
    # ── Intermediate (12th) ────────────────────────────────────
    ("inter_college", sa.String(250), {}),
    ("inter_score", sa.Float(), {}),
    ("inter_passout_year", sa.SmallInteger(), {}),
    # ── Diploma ────────────────────────────────────────────────
    ("diploma_college", sa.String(250), {}),
    ("diploma_score", sa.Float(), {}),
    ("diploma_passout_year", sa.SmallInteger(), {}),
    # ── B.Tech performance ─────────────────────────────────────
    ("btech_cgpa", sa.Float(), {}),
    ("backlogs_count", sa.SmallInteger(), {}),
]


def upgrade() -> None:
    for col_name, col_type, _kw in _NEW_COLUMNS:
        op.add_column(
            "student_profiles",
            sa.Column(col_name, col_type, nullable=True),
        )


def downgrade() -> None:
    for col_name, _col_type, _kw in reversed(_NEW_COLUMNS):
        op.drop_column("student_profiles", col_name)
