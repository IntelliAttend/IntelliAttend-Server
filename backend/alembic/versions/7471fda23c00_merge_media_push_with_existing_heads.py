"""merge media push with existing heads

Revision ID: 7471fda23c00
Revises: 0025, a1b2c3d4e5f6, a1b2c3d4e5f7
Create Date: 2026-08-09 11:40:08.797319

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '7471fda23c00'
down_revision: Union[str, Sequence[str], None] = ('0025', 'a1b2c3d4e5f6', 'a1b2c3d4e5f7')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
