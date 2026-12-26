"""Phase 1: Organization shell, central unit type and tenant-scoped user/device keys.

Revision ID: qa0117_org_shell
Revises: qa0116_voucher_capture_codes

Defensive and idempotent: live dev DB (0097_slot_grids), schema/bootstrap.sql
and the Alembic head disagree on users index/constraint names and firebase_uid
length, so every DDL step checks catalog state first. No existing RLS policy is
touched.
"""

from __future__ import annotations

import hashlib
import re

import sqlalchemy as sa
from alembic import op

revision = "qa0117_org_shell"
down_revision = "qa0116_voucher_capture_codes"
branch_labels = None
depends_on = None

RUNTIME_ROLE = "intelliattend_app"
NEW_TABLES = ("organizations", "organization_domains", "organization_members")


def _org_slug(raw: str, institution_id: str) -> str:
    clean_id = re.sub(r"[^a-z0-9-]", "-", institution_id.lower()).strip("-")
    base = re.sub(r"[^a-z0-9-]", "-", (raw or "").strip().lower()).strip("-")
    if not base or not base[0].isalpha():
        base = f"org-{base}" if base else f"org-{clean_id}"
    return base[:96].rstrip("-") or f"org-{clean_id}"


def _insp():
    return sa.inspect(op.get_bind())


def _tables() -> set[str]:
    return set(_insp().get_table_names())


def _columns(table: str) -> set[str]:
    return {c["name"] for c in _insp().get_columns(table)}


def _indexes(table: str) -> set[str]:
    return {i["name"] for i in _insp().get_indexes(table) if i.get("name")}


def _constraints(table: str) -> set[str]:
    insp = _insp()
    names = set()
    for getter in (
        insp.get_check_constraints,
        insp.get_unique_constraints,
        insp.get_foreign_keys,
    ):
        for row in getter(table):
            if row.get("name"):
                names.add(row["name"])
    pk = insp.get_pk_constraint(table)
    if pk and pk.get("name"):
        names.add(pk["name"])
    return names


def upgrade() -> None:
    bind = op.get_bind()
    tables = _tables()

    if "organizations" not in tables:
        op.create_table(
            "organizations",
            sa.Column("id", sa.String(64), nullable=False),
            sa.Column("name", sa.String(200), nullable=False),
            sa.Column("slug", sa.String(100), nullable=False),
            sa.Column("status", sa.String(32), server_default="active", nullable=False),
            sa.Column("plan", sa.String(64), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("slug", name="uq_organizations_slug"),
            sa.CheckConstraint("status IN ('active', 'suspended', 'archived')", name="ck_organizations_status"),
            sa.CheckConstraint(
                "slug = lower(slug) AND length(slug) BETWEEN 3 AND 100", name="ck_organizations_slug_format"
            ),
        )
    if "organization_domains" not in tables:
        op.create_table(
            "organization_domains",
            sa.Column("id", sa.String(64), nullable=False),
            sa.Column("organization_id", sa.String(64), nullable=False),
            sa.Column("domain", sa.String(255), nullable=False),
            sa.Column("is_primary", sa.Boolean(), server_default=sa.false(), nullable=False),
            sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("domain", name="uq_organization_domains_domain"),
        )
    if "ix_organization_domains_organization_id" not in _indexes("organization_domains"):
        op.create_index("ix_organization_domains_organization_id", "organization_domains", ["organization_id"])
    if "organization_members" not in tables:
        op.create_table(
            "organization_members",
            sa.Column("id", sa.String(64), nullable=False),
            sa.Column("organization_id", sa.String(64), nullable=False),
            sa.Column("firebase_uid", sa.String(255), nullable=True),
            sa.Column("email", sa.String(255), nullable=False),
            sa.Column("org_role", sa.String(32), nullable=False),
            sa.Column("status", sa.String(32), server_default="active", nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.CheckConstraint(
                "org_role IN ('org_owner', 'org_admin', 'org_finance_viewer')",
                name="ck_organization_members_role",
            ),
            sa.CheckConstraint(
                "status IN ('active', 'suspended', 'revoked')", name="ck_organization_members_status"
            ),
        )
    if "ix_organization_members_organization_id" not in _indexes("organization_members"):
        op.create_index("ix_organization_members_organization_id", "organization_members", ["organization_id"])
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_organization_members_org_email "
        "ON organization_members (organization_id, lower(email))"
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_organization_members_org_firebase_uid "
        "ON organization_members (organization_id, firebase_uid) WHERE firebase_uid IS NOT NULL"
    )

    # -- institutions: organization_id + unit_type -----------------------
    inst_cols = _columns("institutions")
    if "organization_id" not in inst_cols:
        op.add_column("institutions", sa.Column("organization_id", sa.String(64), nullable=True))
    inst_constraints = _constraints("institutions")
    if "fk_institutions_organization_id_organizations" not in inst_constraints:
        op.execute(
            "ALTER TABLE institutions ADD CONSTRAINT fk_institutions_organization_id_organizations "
            "FOREIGN KEY (organization_id) REFERENCES organizations(id) ON DELETE RESTRICT"
        )

    # One organization per existing institution (1:1 backfill), deduplicating slugs.
    used_slugs: set[str] = set()
    for inst_id, slug in bind.execute(sa.text("SELECT id, slug FROM institutions ORDER BY id")).all():
        org_id = f"org_{inst_id}"[:64]
        candidate = _org_slug(slug or "", str(inst_id))
        if candidate in used_slugs:
            suffix = hashlib.sha1(str(inst_id).encode()).hexdigest()[:8]
            candidate = f"{candidate[:87]}-{suffix}"
        used_slugs.add(candidate)
        bind.execute(
            sa.text(
                "INSERT INTO organizations (id, name, slug, status, created_at, updated_at) "
                "VALUES (:id, :name, :slug, 'active', now(), now()) ON CONFLICT (id) DO NOTHING"
            ),
            {"id": org_id, "name": str(inst_id), "slug": candidate},
        )
        bind.execute(
            sa.text("UPDATE institutions SET organization_id = :org_id WHERE id = :inst_id"),
            {"org_id": org_id, "inst_id": inst_id},
        )
    bind.execute(sa.text("UPDATE institutions SET organization_id = NULL WHERE organization_id = ''"))
    op.alter_column("institutions", "organization_id", nullable=False)
    if "ix_institutions_organization_id" not in _indexes("institutions"):
        op.create_index("ix_institutions_organization_id", "institutions", ["organization_id"])

    if "unit_type" not in _columns("institutions"):
        op.add_column(
            "institutions",
            sa.Column("unit_type", sa.String(32), server_default="academic", nullable=False),
        )
    inst_constraints = _constraints("institutions")
    if "ck_institutions_unit_type" not in inst_constraints:
        op.execute(
            "ALTER TABLE institutions ADD CONSTRAINT ck_institutions_unit_type "
            "CHECK (unit_type IN ('academic', 'central'))"
        )
    op.execute("ALTER TABLE institutions DROP CONSTRAINT IF EXISTS ck_institutions_type")
    op.execute(
        "ALTER TABLE institutions ADD CONSTRAINT ck_institutions_type "
        "CHECK (institution_type IN ('k12', 'college', 'university', 'coaching', 'central'))"
    )

    # -- defensive users / device_tokens key updates ---------------------
    op.execute("ALTER TABLE users ALTER COLUMN firebase_uid TYPE VARCHAR(255)")
    for name in ("idx_users_firebase_uid", "ix_users_firebase_uid", "ix_users_email"):
        op.execute(f"DROP INDEX IF EXISTS {name}")
    op.execute("ALTER TABLE users DROP CONSTRAINT IF EXISTS uq_users_email")
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_tenant_email "
        "ON users (institution_id, email)"
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_tenant_firebase_uid "
        "ON users (institution_id, firebase_uid) WHERE firebase_uid IS NOT NULL"
    )
    op.execute("DROP INDEX IF EXISTS ix_device_tokens_token")
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_device_tokens_institution_token "
        "ON device_tokens (institution_id, token)"
    )

    # Grants only when the non-bypassrls runtime role exists; existing RLS policies untouched.
    role_exists = bind.execute(
        sa.text("SELECT 1 FROM pg_roles WHERE rolname = :role"), {"role": RUNTIME_ROLE}
    ).scalar()
    if role_exists:
        for table in NEW_TABLES:
            bind.execute(
                sa.text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {RUNTIME_ROLE}")
            )


def downgrade() -> None:
    bind = op.get_bind()
    op.execute("DROP INDEX IF EXISTS ix_device_tokens_institution_token")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_device_tokens_token ON device_tokens (token)")
    op.execute("DROP INDEX IF EXISTS ix_users_tenant_firebase_uid")
    op.execute("DROP INDEX IF EXISTS ix_users_tenant_email")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_email ON users (email)")
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_firebase_uid "
        "ON users (firebase_uid) WHERE firebase_uid IS NOT NULL"
    )
    if "ix_institutions_organization_id" in _indexes("institutions"):
        op.drop_index("ix_institutions_organization_id", "institutions")
    op.execute("ALTER TABLE institutions DROP CONSTRAINT IF EXISTS ck_institutions_unit_type")
    op.execute("ALTER TABLE institutions DROP CONSTRAINT IF EXISTS fk_institutions_organization_id_organizations")
    if "unit_type" in _columns("institutions"):
        op.drop_column("institutions", "unit_type")
    if "organization_id" in _columns("institutions"):
        op.drop_column("institutions", "organization_id")
    op.execute("ALTER TABLE institutions DROP CONSTRAINT IF EXISTS ck_institutions_type")
    op.execute(
        "ALTER TABLE institutions ADD CONSTRAINT ck_institutions_type "
        "CHECK (institution_type IN ('k12', 'college', 'university', 'coaching'))"
    )
    for table in reversed(NEW_TABLES):
        if table in _tables():
            op.drop_table(table)
