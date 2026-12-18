"""Bind guardian OTP challenges to admissions; record the verifying admin.

- ``phone_otp_challenges.admission_id`` — set for challenges issued from the
  admission approval flow (NULL for legacy pre-creation phone challenges).
- ``phone_otp_challenges.provider_message_id`` — OpenWA message id on send.
- ``admissions.guardian_phone_verified_by`` — administrator who verified.

Revision ID: e0a1b2c3d4e5
Revises: w1b2c3d4e5f6
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "e0a1b2c3d4e5"
down_revision = "w1b2c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "phone_otp_challenges",
        sa.Column("admission_id", sa.String(40), nullable=True),
    )
    op.add_column(
        "phone_otp_challenges",
        sa.Column("provider_message_id", sa.String(160), nullable=True),
    )
    op.create_foreign_key(
        "fk_phone_otp_challenges_admission",
        "phone_otp_challenges",
        "admissions",
        ["admission_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_phone_otp_admission", "phone_otp_challenges", ["admission_id"]
    )
    op.add_column(
        "admissions",
        sa.Column("guardian_phone_verified_by", sa.String(128), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("admissions", "guardian_phone_verified_by")
    op.drop_index("ix_phone_otp_admission", table_name="phone_otp_challenges")
    op.drop_constraint(
        "fk_phone_otp_challenges_admission",
        "phone_otp_challenges",
        type_="foreignkey",
    )
    op.drop_column("phone_otp_challenges", "provider_message_id")
    op.drop_column("phone_otp_challenges", "admission_id")
