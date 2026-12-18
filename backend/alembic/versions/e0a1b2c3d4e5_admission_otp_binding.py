"""Bind guardian OTP challenges to admissions; record the verifying admin.

- ``phone_otp_challenges.admission_id`` — set for challenges issued from the
  admission approval flow (NULL for legacy pre-creation phone challenges).
- ``phone_otp_challenges.provider_message_id`` — OpenWA message id on send.
- ``admissions.guardian_phone_verified_by`` — administrator who verified.

Revision ID: e0a1b2c3d4e5
Revises: w1b2c3d4e5f6

Idempotent: the committed structure snapshot already carries these columns on
some databases, so every DDL step is guarded by a catalog lookup.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "e0a1b2c3d4e5"
down_revision = "w1b2c3d4e5f6"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    bind = op.get_bind()
    return bool(
        bind.execute(
            sa.text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = :t AND column_name = :c"
            ),
            {"t": table, "c": column},
        ).first()
    )


def _has_index(name: str) -> bool:
    bind = op.get_bind()
    return bool(bind.execute(sa.text("SELECT to_regclass(:n)"), {"n": name}).first())


def _has_fk(name: str, table: str) -> bool:
    bind = op.get_bind()
    return bool(
        bind.execute(
            sa.text(
                "SELECT 1 FROM pg_constraint WHERE conname = :n AND conrelid = to_regclass(:t)"
            ),
            {"n": name, "t": table},
        ).first()
    )


def _add_column(table: str, column: str, type_: sa.types.TypeEngine) -> None:
    if not _has_column(table, column):
        op.add_column(table, sa.Column(column, type_, nullable=True))


def upgrade() -> None:
    _add_column("phone_otp_challenges", "admission_id", sa.String(40))
    _add_column("phone_otp_challenges", "provider_message_id", sa.String(160))
    if not _has_fk("fk_phone_otp_challenges_admission", "public.phone_otp_challenges") and _has_column(
        "phone_otp_challenges", "admission_id"
    ):
        op.create_foreign_key(
            "fk_phone_otp_challenges_admission",
            "phone_otp_challenges",
            "admissions",
            ["admission_id"],
            ["id"],
            ondelete="CASCADE",
        )
    if not _has_index("ix_phone_otp_admission") and _has_column(
        "phone_otp_challenges", "admission_id"
    ):
        op.create_index(
            "ix_phone_otp_admission", "phone_otp_challenges", ["admission_id"]
        )
    _add_column("admissions", "guardian_phone_verified_by", sa.String(128))


def downgrade() -> None:
    if _has_column("admissions", "guardian_phone_verified_by"):
        op.drop_column("admissions", "guardian_phone_verified_by")
    if _has_index("ix_phone_otp_admission"):
        op.drop_index("ix_phone_otp_admission", table_name="phone_otp_challenges")
    if _has_fk("fk_phone_otp_challenges_admission", "public.phone_otp_challenges"):
        op.drop_constraint(
            "fk_phone_otp_challenges_admission",
            "phone_otp_challenges",
            type_="foreignkey",
        )
    if _has_column("phone_otp_challenges", "provider_message_id"):
        op.drop_column("phone_otp_challenges", "provider_message_id")
    if _has_column("phone_otp_challenges", "admission_id"):
        op.drop_column("phone_otp_challenges", "admission_id")
