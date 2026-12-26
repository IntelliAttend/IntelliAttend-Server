"""Platform API client credentials, scopes, rotation and revocation.

Revision ID: 0066_api_client_credentials
Revises: 0065_support_sessions
Create Date: 2026-11-28

Stage D. Extends the existing institution_clients rows — no duplicate client
table. All new columns are nullable/defaulted so existing data is preserved.
"""

import sqlalchemy as sa
from alembic import op

revision = "0066_api_client_credentials"
down_revision = "0065_support_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("institution_clients", sa.Column("secret_hash", sa.String(64), nullable=True))
    op.add_column(
        "institution_clients", sa.Column("scopes", sa.JSON(), nullable=False,
                                         server_default=sa.text("'[]'"))
    )
    op.add_column(
        "institution_clients", sa.Column("status", sa.String(20), nullable=False,
                                         server_default="ACTIVE")
    )
    op.add_column("institution_clients", sa.Column("rotated_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("institution_clients", sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    for column in ("revoked_at", "rotated_at", "status", "scopes", "secret_hash"):
        op.drop_column("institution_clients", column)
