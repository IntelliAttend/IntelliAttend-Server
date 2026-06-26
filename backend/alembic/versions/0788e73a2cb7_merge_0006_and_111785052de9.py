"""Merge 0006 and 111785052de9

Revision ID: 0788e73a2cb7
Revises: 0006, 111785052de9
Create Date: 2026-06-19 15:02:47.099679

"""
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = '0788e73a2cb7'
down_revision: Union[str, Sequence[str], None] = ('0006', '111785052de9')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
