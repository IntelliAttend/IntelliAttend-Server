"""Examination paper candidate groups and final-paper selections.

Revision ID: 0098_exam_paper_candidates
Revises: 0097_exam_section_metadata

Additive only:

* ``exam_paper_groups`` groups candidate papers for one examination subject.
* ``exam_papers.group_id`` links a permanent paper to its candidate group.
* ``exam_final_paper_selections`` records the exact submitted version,
  submission, assignment and faculty chosen as the final paper, keeping
  superseded decisions as history.

No existing paper, version, submission, assignment, review or token is
rewritten. Existing multi-assignment papers continue to work until the
separate Phase 2 backfill runs.

The same ``tenant_isolation`` RLS policy used by ``0093``-``0095`` is applied
to both new tables. Two PostgreSQL triggers protect the integrity rules that a
plain CHECK cannot express:

* a selection must point at a submitted/locked version;
* a paper with an active final selection cannot be archived or soft-deleted.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import context, op

revision: str = "0098_exam_paper_candidates"
down_revision: str | None = "0097_exam_section_metadata"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

USING = """
(current_setting('app.current_platform', true) = 'true'
 OR institution_id = current_setting('app.current_institution_id', true))
"""


def _tables() -> set[str]:
    if context.is_offline_mode():
        return set()
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    if context.is_offline_mode():
        return set()
    return {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns(table)
    }


def _indexes(table: str) -> set[str]:
    if context.is_offline_mode():
        return set()
    return {index["name"] for index in sa.inspect(op.get_bind()).get_indexes(table)}


def _unique_constraints(table: str) -> set[str]:
    if context.is_offline_mode():
        return set()
    return {
        constraint["name"]
        for constraint in sa.inspect(op.get_bind()).get_unique_constraints(table)
    }


def _foreign_keys(table: str) -> set[str]:
    if context.is_offline_mode():
        return set()
    return {
        constraint["name"]
        for constraint in sa.inspect(op.get_bind()).get_foreign_keys(table)
    }


def _policy(table: str, action: str) -> None:
    op.execute(
        f"""
        DO $$ BEGIN
          IF NOT EXISTS (
            SELECT 1 FROM pg_policy
            WHERE polrelid = 'public.{table}'::regclass AND polname = 'tenant_isolation'
          ) THEN
            CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING ({USING});
          END IF;
        END $$;
        """
        if action == "create"
        else f"DROP POLICY IF EXISTS tenant_isolation ON public.{table}"
    )


def _enable_rls(table: str) -> None:
    op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE ONLY public.{table} FORCE ROW LEVEL SECURITY")
    _policy(table, "create")


def _create_index(table: str, name: str, columns: list[str], *, unique: bool = False) -> None:
    if name not in _indexes(table):
        op.create_index(name, table, columns, unique=unique)


def _create_unique(table: str, name: str, columns: list[str]) -> None:
    if name not in _unique_constraints(table):
        op.create_unique_constraint(name, table, columns)


def upgrade() -> None:
    tables = _tables()

    # ── Tenant-composite targets for the new foreign keys ───────────────
    # A composite FK can only reference a matching unique constraint, so the
    # tenant pair must be declared on every parent table first. ``id`` is
    # already unique, so these constraints cannot reject existing rows.
    _create_unique(
        "examinations", "uq_examinations_institution_id", ["institution_id", "id"]
    )
    _create_unique(
        "exam_templates",
        "uq_exam_templates_institution_id",
        ["institution_id", "id"],
    )
    _create_unique(
        "exam_papers", "uq_exam_papers_institution_id", ["institution_id", "id"]
    )

    # ── Candidate groups ────────────────────────────────────────────────
    if "exam_paper_groups" not in tables:
        op.create_table(
            "exam_paper_groups",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("examination_id", sa.String(36), nullable=False),
            sa.Column("subject_name", sa.String(200), nullable=False),
            sa.Column("subject_code", sa.String(40), nullable=True),
            sa.Column("subject_key", sa.String(200), nullable=False),
            sa.Column("template_id", sa.String(36), nullable=True),
            sa.Column("created_by", sa.String(128), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["institution_id"],
                ["institutions.id"],
                name="fk_exam_paper_groups_institution_id_institutions",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["examination_id"],
                ["examinations.id"],
                name="fk_exam_paper_groups_examination_id_examinations",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["template_id"],
                ["exam_templates.id"],
                name="fk_exam_paper_groups_template_id_exam_templates",
                ondelete="SET NULL",
            ),
            sa.ForeignKeyConstraint(
                ["created_by"],
                ["users.id"],
                name="fk_exam_paper_groups_created_by_users",
                ondelete="SET NULL",
            ),
            # Tenant integrity: the examination must belong to the same
            # institution as the group.
            sa.ForeignKeyConstraint(
                ["institution_id", "examination_id"],
                ["examinations.institution_id", "examinations.id"],
                name="fk_exam_paper_groups_institution_examination",
                ondelete="CASCADE",
            ),
            sa.UniqueConstraint(
                "institution_id",
                "examination_id",
                "subject_key",
                name="uq_exam_paper_groups_institution_examination_subject",
            ),
            sa.UniqueConstraint(
                "institution_id", "id", name="uq_exam_paper_groups_institution_id"
            ),
            sa.UniqueConstraint(
                "institution_id",
                "id",
                "examination_id",
                name="uq_exam_paper_groups_institution_id_examination_id",
            ),
            sa.CheckConstraint(
                "length(trim(subject_key)) > 0",
                name="ck_exam_paper_groups_subject_key",
            ),
        )

    _create_index(
        "exam_paper_groups",
        "ix_exam_paper_groups_tenant_examination",
        ["institution_id", "examination_id"],
    )
    _create_index(
        "exam_paper_groups",
        "ix_exam_paper_groups_tenant_subject",
        ["institution_id", "subject_key"],
    )

    # ── Candidate link on the permanent paper ───────────────────────────
    if "group_id" not in _columns("exam_papers"):
        op.add_column(
            "exam_papers",
            sa.Column("group_id", sa.String(36), nullable=True),
        )
    # Tenant-inclusive foreign keys replace the single-column link: a paper
    # may only reference a group (or examination/template) in its own tenant.
    for name, parent, columns, target_columns, ondelete in (
        (
            "fk_exam_papers_institution_examination",
            "examinations",
            ["institution_id", "examination_id"],
            ["institution_id", "id"],
            "RESTRICT",
        ),
        (
            "fk_exam_papers_institution_template",
            "exam_templates",
            ["institution_id", "template_id"],
            ["institution_id", "id"],
            "RESTRICT",
        ),
        (
            "fk_exam_papers_institution_group",
            "exam_paper_groups",
            ["institution_id", "group_id"],
            ["institution_id", "id"],
            "RESTRICT",
        ),
    ):
        if name not in _foreign_keys("exam_papers"):
            op.create_foreign_key(
                name,
                "exam_papers",
                parent,
                columns,
                target_columns,
                ondelete=ondelete,
            )
    _create_index(
        "exam_papers",
        "ix_exam_papers_tenant_group",
        ["institution_id", "group_id"],
    )

    # ── Composite targets required by the selection FKs ─────────────────
    _create_unique(
        "exam_paper_versions",
        "uq_exam_paper_versions_institution_paper_id_id",
        ["institution_id", "paper_id", "id"],
    )
    _create_unique(
        "exam_paper_assignments",
        "uq_exam_paper_assignments_institution_paper_id_id_faculty",
        ["institution_id", "paper_id", "id", "faculty_user_id"],
    )
    _create_unique(
        "exam_paper_submissions",
        "uq_exam_paper_submissions_institution_paper_id_id",
        ["institution_id", "paper_id", "id"],
    )
    _create_unique(
        "exam_paper_submissions",
        "uq_exam_paper_submissions_institution_version_id_id",
        ["institution_id", "version_id", "id"],
    )
    _create_unique(
        "exam_paper_submissions",
        "uq_exam_paper_submissions_institution_assignment_id_id",
        ["institution_id", "assignment_id", "id"],
    )

    # ── Final-paper selections (current + history) ──────────────────────
    if "exam_final_paper_selections" not in tables:
        op.create_table(
            "exam_final_paper_selections",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("group_id", sa.String(36), nullable=False),
            sa.Column("examination_id", sa.String(36), nullable=False),
            sa.Column("subject_name", sa.String(200), nullable=False),
            sa.Column("subject_code", sa.String(40), nullable=True),
            sa.Column("paper_id", sa.String(36), nullable=False),
            sa.Column("version_id", sa.String(36), nullable=False),
            sa.Column("submission_id", sa.String(36), nullable=False),
            sa.Column("assignment_id", sa.String(36), nullable=False),
            sa.Column("faculty_user_id", sa.String(128), nullable=False),
            sa.Column("selected_by", sa.String(128), nullable=False),
            sa.Column("selected_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("note", sa.Text(), nullable=True),
            sa.ForeignKeyConstraint(
                ["institution_id"],
                ["institutions.id"],
                name="fk_exam_final_selection_institution_id_institutions",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["group_id"],
                ["exam_paper_groups.id"],
                name="fk_exam_final_selection_group_id_exam_paper_groups",
                ondelete="RESTRICT",
            ),
            sa.ForeignKeyConstraint(
                ["examination_id"],
                ["examinations.id"],
                name="fk_exam_final_selection_examination_id_examinations",
                ondelete="RESTRICT",
            ),
            sa.ForeignKeyConstraint(
                ["paper_id"],
                ["exam_papers.id"],
                name="fk_exam_final_selection_paper_id_exam_papers",
                ondelete="RESTRICT",
            ),
            sa.ForeignKeyConstraint(
                ["version_id"],
                ["exam_paper_versions.id"],
                name="fk_exam_final_selection_version_id_exam_paper_versions",
                ondelete="RESTRICT",
            ),
            sa.ForeignKeyConstraint(
                ["submission_id"],
                ["exam_paper_submissions.id"],
                name="fk_exam_final_selection_submission_id_exam_paper_submissions",
                ondelete="RESTRICT",
            ),
            sa.ForeignKeyConstraint(
                ["assignment_id"],
                ["exam_paper_assignments.id"],
                name="fk_exam_final_selection_assignment_id_exam_paper_assignments",
                ondelete="RESTRICT",
            ),
            sa.ForeignKeyConstraint(
                ["faculty_user_id"],
                ["users.id"],
                name="fk_exam_final_selection_faculty_user_id_users",
                ondelete="RESTRICT",
            ),
            sa.ForeignKeyConstraint(
                ["selected_by"],
                ["users.id"],
                name="fk_exam_final_selection_selected_by_users",
                ondelete="RESTRICT",
            ),
            # The paper must belong to the same tenant as the selection.
            sa.ForeignKeyConstraint(
                ["institution_id", "paper_id"],
                ["exam_papers.institution_id", "exam_papers.id"],
                name="fk_exam_final_selection_institution_paper",
                ondelete="RESTRICT",
            ),
            # The version must belong to the selected paper *and* tenant.
            sa.ForeignKeyConstraint(
                ["institution_id", "paper_id", "version_id"],
                [
                    "exam_paper_versions.institution_id",
                    "exam_paper_versions.paper_id",
                    "exam_paper_versions.id",
                ],
                name="fk_exam_final_selection_institution_paper_version",
                ondelete="RESTRICT",
            ),
            # The selection must belong to the group's tenant and examination.
            sa.ForeignKeyConstraint(
                ["institution_id", "group_id", "examination_id"],
                [
                    "exam_paper_groups.institution_id",
                    "exam_paper_groups.id",
                    "exam_paper_groups.examination_id",
                ],
                name="fk_exam_final_selection_institution_group_examination",
                ondelete="RESTRICT",
            ),
            # The submission must belong to the selected paper and tenant ...
            sa.ForeignKeyConstraint(
                ["institution_id", "paper_id", "submission_id"],
                [
                    "exam_paper_submissions.institution_id",
                    "exam_paper_submissions.paper_id",
                    "exam_paper_submissions.id",
                ],
                name="fk_exam_final_selection_institution_paper_submission",
                ondelete="RESTRICT",
            ),
            # ... and to the selected version.
            sa.ForeignKeyConstraint(
                ["institution_id", "version_id", "submission_id"],
                [
                    "exam_paper_submissions.institution_id",
                    "exam_paper_submissions.version_id",
                    "exam_paper_submissions.id",
                ],
                name="fk_exam_final_selection_institution_version_submission",
                ondelete="RESTRICT",
            ),
            # The assignment must be the selected faculty's assignment on this
            # paper, in the same tenant.
            sa.ForeignKeyConstraint(
                ["institution_id", "paper_id", "assignment_id", "faculty_user_id"],
                [
                    "exam_paper_assignments.institution_id",
                    "exam_paper_assignments.paper_id",
                    "exam_paper_assignments.id",
                    "exam_paper_assignments.faculty_user_id",
                ],
                name="fk_exam_final_selection_institution_paper_assignment_faculty",
                ondelete="RESTRICT",
            ),
            # The submission must be the one produced by that assignment.
            sa.ForeignKeyConstraint(
                ["institution_id", "assignment_id", "submission_id"],
                [
                    "exam_paper_submissions.institution_id",
                    "exam_paper_submissions.assignment_id",
                    "exam_paper_submissions.id",
                ],
                name="fk_exam_final_selection_institution_assignment_submission",
                ondelete="RESTRICT",
            ),
            sa.CheckConstraint(
                "superseded_at IS NULL OR superseded_at >= selected_at",
                name="ck_exam_final_paper_selections_superseded_after_selected",
            ),
        )

    _create_index(
        "exam_final_paper_selections",
        "ix_exam_final_paper_selections_tenant_examination",
        ["institution_id", "examination_id"],
    )
    _create_index(
        "exam_final_paper_selections",
        "ix_exam_final_paper_selections_tenant_paper",
        ["institution_id", "paper_id"],
    )
    _create_index(
        "exam_final_paper_selections",
        "ix_exam_final_paper_selections_tenant_faculty",
        ["institution_id", "faculty_user_id"],
    )
    _create_index(
        "exam_final_paper_selections",
        "ix_exam_final_paper_selections_group_history",
        ["group_id", "selected_at"],
    )
    if "uq_exam_final_paper_selections_current" not in _indexes(
        "exam_final_paper_selections"
    ):
        op.create_index(
            "uq_exam_final_paper_selections_current",
            "exam_final_paper_selections",
            ["group_id"],
            unique=True,
            postgresql_where=sa.text("superseded_at IS NULL"),
        )

    # ── Tenant isolation ────────────────────────────────────────────────
    _enable_rls("exam_paper_groups")
    _enable_rls("exam_final_paper_selections")

    # ── Integrity triggers ──────────────────────────────────────────────
    op.execute(
        """
        CREATE OR REPLACE FUNCTION exam_final_selection_validate_version()
        RETURNS trigger AS $$
        DECLARE
          version_status text;
          paper_status text;
          paper_deleted_at timestamptz;
          faculty_institution text;
        BEGIN
          SELECT status INTO version_status
          FROM exam_paper_versions
          WHERE id = NEW.version_id;

          IF version_status IS NULL THEN
            RAISE EXCEPTION 'final selection version does not exist'
              USING ERRCODE = 'foreign_key_violation';
          END IF;

          IF version_status NOT IN ('submitted', 'locked') THEN
            RAISE EXCEPTION 'final selection requires a submitted or locked version'
              USING ERRCODE = 'check_violation';
          END IF;

          SELECT status, deleted_at INTO paper_status, paper_deleted_at
          FROM exam_papers
          WHERE id = NEW.paper_id;

          IF paper_deleted_at IS NOT NULL OR paper_status = 'archived' THEN
            RAISE EXCEPTION 'a final paper cannot be selected from an archived or deleted paper'
              USING ERRCODE = 'check_violation';
          END IF;

          -- Faculty must be a user of the same institution. FUNCTIONS are
          -- SECURITY INVOKER, so tenant RLS still applies: an invisible
          -- cross-tenant user reads as NULL and is rejected (fail closed).
          SELECT institution_id INTO faculty_institution
          FROM users
          WHERE id = NEW.faculty_user_id;

          IF faculty_institution IS NULL
             OR faculty_institution IS DISTINCT FROM NEW.institution_id THEN
            RAISE EXCEPTION 'final selection faculty does not belong to the institution'
              USING ERRCODE = 'check_violation';
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql SET search_path = public;
        """
    )
    op.execute(
        "DROP TRIGGER IF EXISTS trg_exam_final_selection_validate_version "
        "ON exam_final_paper_selections"
    )
    op.execute(
        "CREATE TRIGGER trg_exam_final_selection_validate_version "
        "BEFORE INSERT OR UPDATE ON exam_final_paper_selections "
        "FOR EACH ROW EXECUTE FUNCTION exam_final_selection_validate_version()"
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION exam_paper_guard_final_selection()
        RETURNS trigger AS $$
        BEGIN
          IF (NEW.status = 'archived' AND OLD.status IS DISTINCT FROM 'archived')
             OR (NEW.deleted_at IS NOT NULL AND OLD.deleted_at IS NULL) THEN
            IF EXISTS (
              SELECT 1
              FROM exam_final_paper_selections
              WHERE paper_id = NEW.id
                AND superseded_at IS NULL
            ) THEN
              RAISE EXCEPTION 'a selected final paper cannot be archived or deleted'
                USING ERRCODE = 'check_violation';
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql SET search_path = public;
        """
    )
    op.execute(
        "DROP TRIGGER IF EXISTS trg_exam_papers_guard_final_selection "
        "ON exam_papers"
    )
    op.execute(
        "CREATE TRIGGER trg_exam_papers_guard_final_selection "
        "BEFORE UPDATE ON exam_papers "
        "FOR EACH ROW EXECUTE FUNCTION exam_paper_guard_final_selection()"
    )


def downgrade() -> None:
    # Drop guards first; the schema below is additive and must not delete data.
    op.execute(
        "DROP TRIGGER IF EXISTS trg_exam_papers_guard_final_selection "
        "ON exam_papers"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS trg_exam_final_selection_validate_version "
        "ON exam_final_paper_selections"
    )
    op.execute("DROP FUNCTION IF EXISTS exam_paper_guard_final_selection()")
    op.execute("DROP FUNCTION IF EXISTS exam_final_selection_validate_version()")

    if "exam_final_paper_selections" in _tables():
        _policy("exam_final_paper_selections", "drop")
        op.drop_table("exam_final_paper_selections")

    # The candidate link must be removed before its group table.
    if "ix_exam_papers_tenant_group" in _indexes("exam_papers"):
        op.drop_index("ix_exam_papers_tenant_group", table_name="exam_papers")

    # Drop the tenant-composite paper links before the group table.
    for name in (
        "fk_exam_papers_institution_group",
        "fk_exam_papers_institution_examination",
        "fk_exam_papers_institution_template",
    ):
        if name in _foreign_keys("exam_papers"):
            op.drop_constraint(name, "exam_papers", type_="foreignkey")

    if "group_id" in _columns("exam_papers"):
        op.drop_column("exam_papers", "group_id")

    if "exam_paper_groups" in _tables():
        _policy("exam_paper_groups", "drop")
        op.drop_table("exam_paper_groups")

    for table, names in (
        (
            "exam_paper_submissions",
            (
                "uq_exam_paper_submissions_institution_paper_id_id",
                "uq_exam_paper_submissions_institution_version_id_id",
                "uq_exam_paper_submissions_institution_assignment_id_id",
            ),
        ),
        (
            "exam_paper_assignments",
            ("uq_exam_paper_assignments_institution_paper_id_id_faculty",),
        ),
        (
            "exam_paper_versions",
            ("uq_exam_paper_versions_institution_paper_id_id",),
        ),
        (
            "exam_papers",
            ("uq_exam_papers_institution_id",),
        ),
        (
            "exam_templates",
            ("uq_exam_templates_institution_id",),
        ),
        (
            "examinations",
            ("uq_examinations_institution_id",),
        ),
    ):
        for name in names:
            if name in _unique_constraints(table):
                op.drop_constraint(name, table, type_="unique")
