"""merge faculty pin and timetable branches

Revision ID: ca61a44890bd
Revises: 0093_faculty_pin_no_expiry, 0095_board_profile_section
Create Date: 2026-12-04 11:28:04.953231

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'ca61a44890bd'
down_revision: Union[str, Sequence[str], None] = ('0093_faculty_pin_no_expiry', '0095_board_profile_section')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
