from datetime import UTC, datetime

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, Integer, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.constants import DEFAULT_FISCAL_START_MONTH
from app.models.base import Base


class Institution(Base):
    __tablename__ = "institutions"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    # Migration qa0115 backfills and enforces NOT NULL in PostgreSQL; the ORM
    # stays nullable so legacy SQLite test fixtures can construct bare rows.
    organization_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    unit_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="academic", server_default="academic"
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=True)
    domain: Mapped[str] = mapped_column(String(100), nullable=True)
    slug: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    timezone: Mapped[str] = mapped_column(String(50), nullable=False, default="Asia/Kolkata")
    isolation_mode: Mapped[str] = mapped_column(String(10), nullable=False, default="pool")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")

    # --- Identity metadata (who the institution actually is) -------------
    # These are facts about the tenant, not tenant-specific code branches.
    # `server_default` mirrors migration 0070 (NOT NULL DEFAULT ...). Without it,
    # an ORM-created schema (e.g. the RLS rehearsal) has no database default, so
    # raw SQL INSERTs that omit these columns fail with a NOT NULL violation.
    legal_name: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=""
    )
    display_name: Mapped[str] = mapped_column(
        String(120), nullable=False, default="", server_default=""
    )
    institution_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="college", server_default="college"
    )
    affiliation_board: Mapped[str | None] = mapped_column(String(120), nullable=True)
    affiliation_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    address_line1: Mapped[str | None] = mapped_column(String(200), nullable=True)
    address_line2: Mapped[str | None] = mapped_column(String(200), nullable=True)
    city: Mapped[str | None] = mapped_column(String(100), nullable=True)
    state: Mapped[str | None] = mapped_column(String(100), nullable=True)
    postal_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    country: Mapped[str] = mapped_column(
        String(60), nullable=False, default="IN", server_default="IN"
    )
    contact_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    contact_phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    fiscal_year_start_month: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=DEFAULT_FISCAL_START_MONTH,
        server_default=str(DEFAULT_FISCAL_START_MONTH),
    )
    progression_rule: Mapped[str] = mapped_column(
        String(20), nullable=False, default="annual_grade", server_default="annual_grade"
    )

    # --- Tenant-owned profile, branding & document watermarks -------------
    # Stable (non-expiring) cache-busted branding URLs; raw binary assets live
    # in artifacts. Never store R2 presigned URLs here.
    logo_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    motto: Mapped[str | None] = mapped_column(String(200), nullable=True)
    managing_trust_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    established_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    website_url: Mapped[str | None] = mapped_column(String(300), nullable=True)
    district: Mapped[str | None] = mapped_column(String(120), nullable=True)
    admissions_phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    whatsapp_number: Mapped[str | None] = mapped_column(String(40), nullable=True)
    official_codes: Mapped[dict] = mapped_column(
        JSONB().with_variant(JSON, "sqlite"),
        nullable=False, default=dict, server_default="{}",
    )
    primary_color: Mapped[str | None] = mapped_column(String(7), nullable=True)
    institution_banner_storage_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    banner_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    watermark_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="auto", server_default="auto"
    )
    watermark_opacity: Mapped[int] = mapped_column(
        Integer, nullable=False, default=16, server_default="16"
    )
    watermark_placement: Mapped[str] = mapped_column(
        String(16), nullable=False, default="center", server_default="center"
    )
    watermark_apply_to: Mapped[dict] = mapped_column(
        JSONB().with_variant(JSON, "sqlite"),
        nullable=False, default=lambda: {"receipts": True, "vouchers": True, "admissions": True, "certificates": True, "id_cards": False},
        server_default='{"receipts": true, "vouchers": true, "admissions": true, "certificates": true, "id_cards": false}',
    )
    watermark_auto_storage_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    watermark_custom_storage_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    watermark_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    entitlement_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        # The tenant lifecycle vocabulary. `app/core/tenant_lifecycle.py`
        # owns it; migration 0069 owns it on PostgreSQL, and
        # tests/architecture/test_sqlite_postgres_constraints.py checks the
        # two against each other so they cannot drift.
        #
        # `active` is the only state in which a tenant may be used. The
        # three pre-live states mean "still being built" — the school may
        # sign in and configure itself. The three off states mean "not
        # using the product" — nobody may sign in.
        CheckConstraint(
            "status IN ('provisioning', 'configuring', 'validating', 'active',"
            " 'suspended', 'exiting', 'archived')",
            name="ck_institutions_status",
        ),
        CheckConstraint(
            "isolation_mode IN ('pool', 'dedicated')", name="ck_institutions_isolation_mode"
        ),
        CheckConstraint(
            "institution_type IN ('k12', 'college', 'university', 'coaching', 'central')",
            name="ck_institutions_type",
        ),
        CheckConstraint(
            "unit_type IN ('academic', 'central')", name="ck_institutions_unit_type"
        ),
        CheckConstraint(
            "progression_rule IN ('annual_grade', 'credit_based')",
            name="ck_institutions_progression_rule",
        ),
        CheckConstraint(
            "fiscal_year_start_month BETWEEN 1 AND 12",
            name="ck_institutions_fiscal_month",
        ),
        CheckConstraint(
            # Mirror of `slug ~ '^[a-z][a-z0-9-]{2,31}$'` (migration
            # 0043, the authoritative PostgreSQL constraint). SQLite has no
            # `~`, so this is the shape check.
            #
            # The previous SQLite form checked only that the slug was
            # lowercase, 3..32 characters, and started with a letter. That
            # PERMITTED characters PostgreSQL rejects - "my_school",
            # "my school" - so a slug that passes the test suite could fail
            # in production.
            #
            # `dialect="sqlite"` says what this is: the SQLite mirror of
            # the PostgreSQL constraint, not a portable substitute for it.
            # The equivalence is pinned by
            # tests/architecture/test_sqlite_postgres_constraints.py.
            "slug = lower(slug)"
            " AND length(slug) BETWEEN 3 AND 32"
            " AND substr(slug, 1, 1) BETWEEN 'a' AND 'z'"
            " AND substr(slug, 2) NOT GLOB '*[^a-z0-9-]*'",
            name="ck_institutions_slug_format",
        ).ddl_if(dialect="sqlite"),
    )

    organization = relationship("Organization")
    domains = relationship(
        "InstitutionDomain", back_populates="institution", cascade="all, delete-orphan"
    )
    modules = relationship(        "InstitutionModule", back_populates="institution", cascade="all, delete-orphan"
    )
    roles = relationship(
        "InstitutionRole", back_populates="institution", cascade="all, delete-orphan"
    )
    users = relationship("User", back_populates="institution")
    departments = relationship("Department", back_populates="institution")
    courses = relationship("Course", back_populates="institution")
    rooms = relationship("Room", back_populates="institution")
    slot_definitions = relationship("SlotDefinition", back_populates="institution")
