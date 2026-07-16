"""add_subject_code_to_resources

Revision ID: edace3c6f24d
Revises: 2c9003bc4d21
Create Date: 2026-06-28 16:26:00.416995

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'edace3c6f24d'
down_revision: Union[str, Sequence[str], None] = '2c9003bc4d21'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('resources', sa.Column('subject_code', sa.String(length=50), nullable=True))
    op.create_index(op.f('ix_resources_subject_code'), 'resources', ['subject_code'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_resources_subject_code'), table_name='resources')
    op.drop_column('resources', 'subject_code')
