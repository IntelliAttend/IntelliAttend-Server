"""flower_new_one — register the template for existing institutions.

Revision ID: 0069_flower_one_template_seed
Revises: 0068_flower_new_one_fields
Create Date: 2026-12-01

The ID Cards Templates tab reads tenant rows from ``id_card_templates``, not
the frontend seed data. This migration adds one idempotent row per existing
institution so the new theme is immediately selectable. Existing templates are
never updated or removed.
"""

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0069_flower_one_template_seed"
down_revision = "0068_flower_new_one_fields"
branch_labels = None
depends_on = None

CODE = "flower_new_one"
NAME = "Flower New One"
AUDIENCE = "student_floral"
PALETTE = {
    "header": "#FFE0EB",
    "body": "linear-gradient(160deg, #FFF1F6 0%, #FFE0EB 100%)",
    "ink": "#1B2A4A",
    "accent": "#EC5F93",
}
FIELD_LAYOUT = [
    "name", "admissionNo", "className", "fatherName", "village",
    "phone", "category", "photo", "qr",
]


def _templates_table(bind: sa.Connection) -> sa.Table:
    metadata = sa.MetaData()
    return sa.Table("id_card_templates", metadata, autoload_with=bind)


def upgrade() -> None:
    bind = op.get_bind()
    table = _templates_table(bind)
    institutions = [
        row[0]
        for row in bind.execute(sa.text("SELECT id FROM institutions"))
    ]
    for institution_id in institutions:
        exists = bind.execute(
            sa.select(sa.literal(1)).select_from(table).where(
                table.c.institution_id == institution_id,
                table.c.code == CODE,
                table.c.version == 1,
            )
        ).scalar_one_or_none()
        if exists is not None:
            continue
        now = datetime.now(UTC)
        bind.execute(
            table.insert().values(
                institution_id=institution_id,
                code=CODE,
                name=NAME,
                audience=AUDIENCE,
                palette=PALETTE,
                field_layout=FIELD_LAYOUT,
                enabled=True,
                version=1,
                created_at=now,
                updated_at=now,
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    table = _templates_table(bind)
    bind.execute(table.delete().where(table.c.code == CODE))
