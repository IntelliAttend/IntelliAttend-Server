"""The RLS rehearsal must judge a revision by lineage, not by numeric prefix."""

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

from scripts.rehearse_rls_cutover import _lineage_covers_rls

BACKEND = Path(__file__).resolve().parents[2]


def test_letter_prefixed_head_covers_rls_migration():
    script = ScriptDirectory.from_config(Config(str(BACKEND / "alembic.ini")))
    head = script.get_current_head()
    assert not head[:4].isdigit(), "this regression needs a non-numeric head"
    assert _lineage_covers_rls(head, str(BACKEND))


def test_revision_before_rls_is_not_covered():
    assert not _lineage_covers_rls("0065_discipline_messaging", str(BACKEND))
