"""0025_merge_allocation_and_section_id

Revision ID: 82aa6b9fe145
Revises: 0024, 794449a2399a
Create Date: 2026-07-11 22:17:33.254884

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '82aa6b9fe145'
down_revision: Union[str, Sequence[str], None] = ('0024', '794449a2399a')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
