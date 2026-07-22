"""add resources table

Revision ID: 2c9003bc4d21
Revises: 0009
Create Date: 2026-06-27 22:49:45.039719

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '2c9003bc4d21'
down_revision: Union[str, Sequence[str], None] = '0009'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('resources',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('institution_id', sa.String(length=20), nullable=False),
        sa.Column('faculty_id', sa.String(length=128), nullable=False),
        sa.Column('file_name', sa.String(length=512), nullable=False),
        sa.Column('storage_path', sa.String(length=1024), nullable=False),
        sa.Column('file_size', sa.BigInteger(), nullable=False),
        sa.Column('mime_type', sa.String(length=128), nullable=False),
        sa.Column('sha256_hash', sa.String(length=64), nullable=False),
        sa.Column('scope', sa.String(length=20), nullable=False),
        sa.Column('allowed_sections', sa.Text(), nullable=True),
        sa.Column('security_status', sa.String(length=20), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['faculty_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_resources_faculty_id'), 'resources', ['faculty_id'], unique=False)
    op.create_index('ix_resources_hash_institution', 'resources', ['sha256_hash', 'institution_id'], unique=False)
    op.create_index(op.f('ix_resources_institution_id'), 'resources', ['institution_id'], unique=False)
    op.create_index('ix_resources_scope', 'resources', ['scope', 'institution_id'], unique=False)
    op.create_index(op.f('ix_resources_sha256_hash'), 'resources', ['sha256_hash'], unique=False)


def downgrade() -> None:
    op.drop_table('resources')
