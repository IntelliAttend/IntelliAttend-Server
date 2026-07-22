"""add short_name to courses

Revision ID: 0019
Revises: 0018
Create Date: 2025-07-02

"""
from alembic import op
import sqlalchemy as sa


revision = '0019'
down_revision = '0018'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('courses', sa.Column('short_name', sa.String(20), nullable=True))


def downgrade() -> None:
    op.drop_column('courses', 'short_name')
