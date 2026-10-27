"""0045_create_session_workspaces

Revision ID: 0045_session_workspaces
Revises: 0044_tap_events
Create Date: 2026-07-19 12:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0045_session_workspaces"
down_revision: Union[str, Sequence[str], None] = "0044_tap_events"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "session_workspaces",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column(
            "session_id",
            sa.String(length=36),
            sa.ForeignKey("attendance_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("phase", sa.String(length=30), nullable=False, server_default="INITIATED"),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("session_id", name="uq_session_workspaces_session_id"),
    )
    op.create_index(
        op.f("ix_workspace_session_id"), "session_workspaces", ["session_id"], unique=True
    )
    op.create_index(op.f("ix_workspace_phase"), "session_workspaces", ["phase"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_workspace_phase"), table_name="session_workspaces")
    op.drop_index(op.f("ix_workspace_session_id"), table_name="session_workspaces")
    op.drop_table("session_workspaces")
