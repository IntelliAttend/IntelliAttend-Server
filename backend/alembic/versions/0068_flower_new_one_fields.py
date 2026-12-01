"""flower_new_one — optional ID-card student fields, institution card branding
and short verification tokens.

Revision ID: 0068_flower_new_one_fields
Revises: 0067_idcard_user_access
Create Date: 2026-12-01

Every column is nullable with no backfill: existing students, institutions and
cards continue to work unchanged. The short-token table is an additive mapping
used only by the new theme; the existing signed long URLs keep working.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0068_flower_new_one_fields"
down_revision = "0067_idcard_user_access"
branch_labels = None
depends_on = None

BIGINT_PK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    # Optional student fields for the isolated pink floral card theme.
    with op.batch_alter_table("student_profiles") as batch:
        batch.add_column(sa.Column("photo_url", sa.String(512), nullable=True))
        batch.add_column(sa.Column("village", sa.String(120), nullable=True))
        batch.add_column(sa.Column("category", sa.String(60), nullable=True))

    # Tenant card branding (read by the flower_new_one header/QR area).
    with op.batch_alter_table("idcard_institution_settings") as batch:
        batch.add_column(sa.Column("card_address", sa.String(300), nullable=True))
        batch.add_column(sa.Column("card_phone", sa.String(40), nullable=True))
        batch.add_column(
            sa.Column(
                "card_mottos",
                JSONB().with_variant(sa.JSON(), "sqlite"),
                nullable=False,
                server_default=sa.text("'[]'"),
            )
        )

    # Short /v/<token> mapping. Valid only while the referenced card's status
    # fingerprint matches; blocking or reissuing invalidates it immediately.
    op.create_table(
        "idcard_short_tokens",
        sa.Column("token", sa.String(24), primary_key=True),
        sa.Column("card_id", BIGINT_PK, nullable=False, index=True),
        sa.Column("tenant_id", sa.String(20), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index(
        "uq_idcard_short_token_card", "idcard_short_tokens", ["card_id"], unique=True
    )


def downgrade() -> None:
    op.drop_index("uq_idcard_short_token_card", table_name="idcard_short_tokens")
    op.drop_table("idcard_short_tokens")

    with op.batch_alter_table("idcard_institution_settings") as batch:
        batch.drop_column("card_mottos")
        batch.drop_column("card_phone")
        batch.drop_column("card_address")

    with op.batch_alter_table("student_profiles") as batch:
        batch.drop_column("category")
        batch.drop_column("village")
        batch.drop_column("photo_url")
