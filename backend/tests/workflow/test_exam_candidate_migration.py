"""Static guardrails for the 0098 candidate/selection migration.

The migration itself is not executed here. These tests pin the revision
chain and the safety-critical DDL so a future edit cannot silently drop the
partial unique index, RLS policies or PostgreSQL triggers.
"""

from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

BACKEND = Path(__file__).resolve().parents[2]
MIGRATION = BACKEND / "alembic" / "versions" / "0098_exam_paper_candidates.py"


def _source() -> str:
    return MIGRATION.read_text(encoding="utf-8")


def test_migration_is_the_single_head_after_0097() -> None:
    config = Config(str(BACKEND / "alembic.ini"))
    script = ScriptDirectory.from_config(config)
    # 0099/0100 (exam follow-ups), 0101 (user tenant backfill) and 0102
    # (stale category CHECK cleanup) extend this chain, so the single head sits
    # after 0098, not at it.
    # Our four forward-only hardening revisions sit on top of 0102.
    # Integration: our 3 org migrations (qa0117..qa0119) sit on top of
    # origin/school-dev's qa0116_voucher_capture_codes head.
    assert script.get_current_head() == "qa0130_plane_separation_no_platform_roles_in_tenant"
    revision = script.get_revision("0098_exam_paper_candidates")
    assert revision is not None
    assert revision.down_revision == "0097_exam_section_metadata"


def test_migration_is_additive_and_does_not_backfill() -> None:
    source = _source()
    # No data backfill or destructive DDL belongs in this phase.
    assert "INSERT INTO" not in source
    assert "DELETE FROM" not in source
    assert 'op.drop_table("exam_papers")' not in source
    # The downgrade may drop only the new tables/column/constraints.
    assert 'op.drop_column("exam_papers", "group_id")' in source


def test_migration_creates_the_group_and_selection_objects() -> None:
    source = _source()
    for needle in (
        '"exam_paper_groups"',
        '"exam_final_paper_selections"',
        "group_id",
        "uq_exam_paper_groups_institution_examination_subject",
        "uq_exam_paper_groups_institution_id",
        "uq_exam_paper_groups_institution_id_examination_id",
        "uq_exam_paper_versions_institution_paper_id_id",
        "uq_exam_paper_assignments_institution_paper_id_id_faculty",
        "uq_exam_paper_submissions_institution_paper_id_id",
        "uq_exam_paper_submissions_institution_version_id_id",
        "uq_exam_paper_submissions_institution_assignment_id_id",
        "fk_exam_final_selection_institution_paper",
        "fk_exam_final_selection_institution_paper_version",
        "fk_exam_final_selection_institution_group_examination",
        "fk_exam_final_selection_institution_paper_submission",
        "fk_exam_final_selection_institution_version_submission",
        "fk_exam_final_selection_institution_paper_assignment_faculty",
        "fk_exam_final_selection_institution_assignment_submission",
    ):
        assert needle in source, needle


def test_migration_enforces_tenant_integrity_on_every_reference() -> None:
    """A selection must not reference another tenant's group or paper."""
    source = _source()
    for needle in (
        '["institution_id", "group_id", "examination_id"]',
        '["institution_id", "paper_id", "version_id"]',
        '["institution_id", "paper_id", "submission_id"]',
        '["institution_id", "version_id", "submission_id"]',
        '["institution_id", "paper_id", "assignment_id", "faculty_user_id"]',
        '["institution_id", "assignment_id", "submission_id"]',
        "fk_exam_papers_institution_group",
        "fk_exam_papers_institution_examination",
        "fk_exam_papers_institution_template",
        "uq_exam_papers_institution_id",
        "uq_examinations_institution_id",
        "uq_exam_templates_institution_id",
    ):
        assert needle in source, needle
    # The old single-column group link must be gone.
    assert "fk_exam_papers_group_id_exam_paper_groups" not in source


def test_migration_does_not_use_single_column_group_link() -> None:
    source = _source()
    # The paper's group FK must include institution_id so cross-tenant groups
    # are rejected by PostgreSQL, not merely hidden by RLS.
    assert '"fk_exam_papers_institution_group"' in source
    assert '["institution_id", "group_id"]' in source


def test_one_active_selection_and_history_are_enforced() -> None:
    source = _source()
    assert "uq_exam_final_paper_selections_current" in source
    assert "postgresql_where=sa.text(\"superseded_at IS NULL\")" in source
    assert '"superseded_at"' in source


def test_tenant_isolation_policies_are_applied() -> None:
    source = _source()
    assert '_enable_rls("exam_paper_groups")' in source
    assert '_enable_rls("exam_final_paper_selections")' in source
    assert "ENABLE ROW LEVEL SECURITY" in source
    assert "FORCE ROW LEVEL SECURITY" in source
    assert "CREATE POLICY tenant_isolation" in source


def test_postgres_guards_exist() -> None:
    source = _source()
    assert "exam_final_selection_validate_version" in source
    assert "trg_exam_final_selection_validate_version" in source
    assert "exam_paper_guard_final_selection" in source
    assert "trg_exam_papers_guard_final_selection" in source
    assert "version_status NOT IN ('submitted', 'locked')" in source
    assert "a final paper cannot be selected from an archived or deleted paper" in source
    assert "a selected final paper cannot be archived or deleted" in source
    # Tenant safety for the faculty reference, and hardened search_path.
    assert "final selection faculty does not belong to the institution" in source
    assert "SET search_path = public" in source


def test_migration_preserves_existing_records_on_downgrade() -> None:
    source = _source()
    # The downgrade is allowed to drop only new objects and the new column.
    assert 'op.drop_table("exam_final_paper_selections")' in source
    assert 'op.drop_table("exam_paper_groups")' in source
    assert 'op.drop_column("exam_papers", "group_id")' in source
    assert 'op.drop_table("exam_papers")' not in source
