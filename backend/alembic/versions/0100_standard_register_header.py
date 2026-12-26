"""Mid1-style letterhead for the standard register template

The platform's ``system_college_register`` starter (materialised per
institution as an immutable ``is_system`` row) used to print two code rows in
its header: ``Code No / Regulation / Time`` and ``Max. Marks / Program /
Date``. That crowded the letterhead and is not the arrangement institutions use
in practice.

The header is now the clean, balanced Mid1 layout: the exam codes sit on their
own line above the letterhead (``Code No`` left, ``Regulation`` right), then the
logos flank the centred institution, followed by the Roll-No grid and the
separator rule. Time, Date, Max. Marks and Program are gone.

``TemplateService.ensure_system_templates`` only materialises rows that are
missing, so the new default in ``_DEFAULT_TEMPLATES`` reaches freshly onboarded
institutions but not the ones already seeded. This migration rewrites the
existing rows in place; system templates are immutable, so there is nothing an
institution could have customised here.

Revision ID: 0100_standard_register_header
Revises: 0099_exam_category_catalogue
Create Date: 2026-12-13
"""

import json

import sqlalchemy as sa
from alembic import op

revision = "0100_standard_register_header"
down_revision = "0099_exam_category_catalogue"
branch_labels = None
depends_on = None

_TABLE = "exam_templates"
_CODE = "system_college_register"

#: The header exactly as the designer renders it after this migration.
_NEW_HEADER = {
    "left_text": {"enabled": True, "text": "Code No: {subject_code}"},
    "right_text": {"enabled": True, "text": "{regulation}"},
    "roll_no": {
        "enabled": True,
        "label": "Roll No",
        "rows": 1,
        "columns": 12,
        "box_style": "box",
    },
}

#: The previous header, restored on downgrade.
_OLD_HEADER = {
    "rows": [
        {
            "id": "college_reg_r1",
            "left": "Code No: {subject_code}",
            "center": "Regulation: {regulation}",
            "right": "Time: {time}",
            "font_size": 10,
            "visible": True,
        },
        {
            "id": "college_reg_r2",
            "left": "Max. Marks: {max_marks}",
            "center": "Program: {program}",
            "right": "Date: {date}",
            "font_size": 10,
            "visible": True,
        },
    ],
    "roll_no": {
        "enabled": True,
        "label": "Roll No",
        "rows": 1,
        "columns": 12,
        "box_style": "box",
    },
}


def _replace_header(header: dict) -> None:
    op.execute(
        sa.text(
            f"UPDATE {_TABLE} "
            "SET design_json = jsonb_set(design_json, '{header}', CAST(:header AS jsonb)) "
            "WHERE is_system IS TRUE AND code = :code"
        ).bindparams(header=json.dumps(header), code=_CODE)
    )


def upgrade() -> None:
    _replace_header(_NEW_HEADER)


def downgrade() -> None:
    _replace_header(_OLD_HEADER)
