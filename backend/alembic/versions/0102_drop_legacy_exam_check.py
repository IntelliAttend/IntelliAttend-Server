"""Drop the stale narrow category CHECK left by 0093 on examinations.

Migration 0099 widened ``examinations.category`` by dropping/recreating the
constraint it expected (``ck_examinations_category``). Migration 0093 had
actually created a differently-named constraint
(``ck_examinations_ck_examinations_category``) from the ORM CheckConstraint,
so both checks survived. The legacy one still restricts the column to the
original eight values, which makes every new K-12/higher-ed category from
``app.core.exam_categories`` fail with an opaque 409 on real databases.

This migration removes only that stale constraint. 0099's wider check remains
authoritative and still accepts all legacy values, so no data is rewritten.

Revision ID: 0102_drop_legacy_exam_check
Revises: 0101_backfill_user_tenant
"""

from alembic import op

revision = "0102_drop_legacy_exam_check"
down_revision = "0101_backfill_user_tenant"
branch_labels = None
depends_on = None

_STALE = "ck_examinations_ck_examinations_category"
_LEGACY_VALUES = (
    "internal_assessment", "mid_term", "semester_end", "supplementary",
    "backlog", "model", "practical", "school",
)


def upgrade() -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
          IF EXISTS (
            SELECT 1 FROM pg_constraint WHERE conname = '{_STALE}'
          ) THEN
            ALTER TABLE examinations DROP CONSTRAINT {_STALE};
          END IF;
        END $$;
        """
    )


def downgrade() -> None:
    # Restore the narrow check only if no row depends on a newer category.
    values = ", ".join(f"'{v}'" for v in _LEGACY_VALUES)
    op.execute(
        f"""
        DO $$
        BEGIN
          IF NOT EXISTS (
            SELECT 1 FROM pg_constraint WHERE conname = '{_STALE}'
          ) AND NOT EXISTS (
            SELECT 1 FROM examinations WHERE category NOT IN ({values})
          ) THEN
            ALTER TABLE examinations ADD CONSTRAINT {_STALE}
              CHECK (category IN ({values}));
          END IF;
        END $$;
        """
    )
