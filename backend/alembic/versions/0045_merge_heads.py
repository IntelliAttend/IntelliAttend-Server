"""merge tenant metadata and transport heads

Two independent branches grew from 0042: the transport domain
(0043_transport -> 0044_tap_events) and tenant registry metadata
(0043_tenant_metadata). Neither depends on the other; merge them so
`alembic upgrade head` has a single target again.

Revision ID: 0045_merge_heads
Revises: 0043_tenant_metadata, 0044_tap_events
Create Date: 2026-11-08
"""

revision = "0045_merge_heads"
down_revision = ("0043_tenant_metadata", "0044_tap_events")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
