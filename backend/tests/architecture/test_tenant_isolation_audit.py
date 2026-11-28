"""The tenant-isolation gate itself.

`scripts/audit_tenant_isolation.py` is the thing that stops a cross-tenant
read from being merged. It is a ratchet, not a proof - but a ratchet that
stops working is worse than no ratchet, because it reports PASS.

These tests run the real script against synthetic modules and check that it
catches what it must catch, and accepts only what it should.

    python -m pytest tests/architecture/test_tenant_isolation_audit.py -v
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent.parent
APP = BACKEND / "app"
MODELS = APP / "models"
AUDIT = BACKEND / "scripts" / "audit_tenant_isolation.py"

# A model the audit must treat as tenant-owned. The audit discovers
# tenant-owned models by scanning app/models/ for a class that inherits
# Base and declares institution_id - so the probe model has to live
# there, in its own file, exactly as a real one would.
TENANT_MODEL = '''
class Fake(Base):
    __tablename__ = "fake_audit_probe"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(String(40), nullable=False)
'''


def _run_audit() -> tuple[int, str]:
    """Run the audit and return (exit code, output)."""
    proc = subprocess.run(
        [sys.executable, str(AUDIT), "--check-baseline"],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        timeout=300,
    )
    return proc.returncode, proc.stdout + proc.stderr


@pytest.fixture
def probe():
    """Write a synthetic model + module into app/, and remove them after.

    The model file is what makes the audit treat `Fake` as tenant-owned;
    the module file is where the leak would be.
    """
    written: list[Path] = []
    model_path = MODELS / "zz_audit_probe_model.py"
    model_path.write_text(TENANT_MODEL, encoding="utf-8")
    written.append(model_path)

    def _write(body: str, name: str = "zz_audit_probe.py") -> Path:
        path = APP / name
        path.write_text(body, encoding="utf-8")
        written.append(path)
        return path

    yield _write

    for path in written:
        path.unlink(missing_ok=True)


def _is_reported(output: str, model: str) -> bool:
    return model in output


class TestTheGateCatchesLeaks:
    def test_an_unscoped_select_is_caught(self, probe):
        probe(
            TENANT_MODEL
            + """
async def leak(session):
    result = await session.execute(select(Fake))
    return result.all()
"""
        )
        code, out = _run_audit()
        assert code != 0, "an unscoped select must fail the gate"
        assert _is_reported(out, "Fake"), "the unscoped select must be named"

    def test_a_primary_key_fetch_is_caught(self, probe):
        probe(
            TENANT_MODEL
            + """
async def leak(session):
    return await session.get(Fake, "some-id")
"""
        )
        code, out = _run_audit()
        assert code != 0, "a primary-key fetch must fail the gate"
        assert "PRIMARY-KEY" in out

    def test_a_select_with_no_filter_but_a_where_is_caught(self, probe):
        """A filter that is not about the tenant is not a filter."""
        probe(
            TENANT_MODEL
            + """
async def leak(session):
    result = await session.execute(select(Fake).where(Fake.id == "x"))
    return result.all()
"""
        )
        code, out = _run_audit()
        assert code != 0
        assert _is_reported(out, "Fake")


class TestTheGateAcceptsScopedReads:
    def test_a_scope_select_wrapped_read_is_accepted(self, probe):
        probe(
            TENANT_MODEL
            + """
async def fine(session):
    result = await session.execute(scope_select(select(Fake), Fake))
    return result.all()
"""
        )
        code, out = _run_audit()
        assert code == 0, f"scope_select must be accepted: {out}"
        assert "UNSCOPED select() on tenant-owned models: 0" in out

    def test_an_explicitly_tenant_filtered_read_is_accepted(self, probe):
        """A read that names institution_id is scoped.

        The audit can see that a query names the tenant column, not that it
        names the RIGHT one. That is the known limit of a static ratchet,
        and the reason the diff is reviewed.
        """
        probe(
            TENANT_MODEL
            + """
async def fine(session, institution_id):
    result = await session.execute(
        select(Fake).where(Fake.institution_id == institution_id)
    )
    return result.all()
"""
        )
        code, out = _run_audit()
        assert code == 0, f"an institution_id filter must be accepted: {out}"

    def test_a_reviewed_exemption_is_accepted(self, probe):
        probe(
            TENANT_MODEL
            + """
async def deliberate(session, institution_id):
    result = await session.execute(
        select(Fake).where(  # audit-exempt: deliberate cross-tenant reporting, reviewed
            Fake.institution_id == institution_id
        )
    )
    return result.all()
"""
        )
        code, out = _run_audit()
        assert code == 0, f"a reviewed exemption must be accepted: {out}"

    def test_a_guard_fetch_is_accepted(self, probe):
        probe(
            TENANT_MODEL
            + """
async def fine(session):
    return guard_fetch_or_none(await session.get(Fake, "some-id"))
"""
        )
        code, out = _run_audit()
        assert code == 0, f"guard_fetch_or_none must be accepted: {out}"


class TestTheGateIsHonest:
    def test_a_clean_tree_passes(self):
        code, out = _run_audit()
        assert code == 0, f"the tree must be clean: {out}"
        assert "no new findings beyond the baseline" in out

    def test_the_baseline_is_empty(self):
        """A baseline with entries in it is a ratchet that never tightens.

        The commit that scoped every read replaced hundreds of legacy
        sites. The baseline stayed empty, which is the only way the
        "the number may not go UP" rule is worth anything.
        """
        import json

        baseline = json.loads(
            (BACKEND / "scripts" / "tenant_isolation_baseline.json").read_text()
        )
        for kind, entries in baseline.items():
            assert entries == [], (
                f"the {kind} baseline is not empty ({len(entries)} entries). "
                "Re-baseline only deliberately, and only for a reviewed reason."
            )


class TestTheGateCoversTheOperationalRoots:
    """A leak outside `app/` is still a leak.

    The audit used to read only `app/`, so a consolidation script or a
    data migration could update one tenant's rows without a filter and
    nothing would say so.
    """

    def test_a_leak_in_a_script_is_caught(self, probe):
        path = BACKEND / "scripts" / "zz_audit_probe_script.py"
        path.write_text(
            "async def leak(session):\n"
            "    result = await session.execute(select(Fake))\n"
            "    return result.all()\n",
            encoding="utf-8",
        )
        try:
            code, out = _run_audit()
            assert code != 0, "a leak in an operational script must fail the gate"
            assert _is_reported(out, "Fake")
        finally:
            path.unlink(missing_ok=True)

    def test_a_leak_in_a_migration_is_exempt_because_migrations_are_cross_tenant(
        self, probe
    ):
        """Migrations run once, as the owner, over the whole table.

        A migration that fixed every row's timezone could not have been
        tenant-scoped and still have fixed every row. Flagging that as a
        leak would make legitimate data migrations impossible.
        """
        path = (
            BACKEND
            / "alembic"
            / "versions"
            / "zz_audit_probe_migration.py"
        )
        path.write_text(
            "def upgrade():\n"
            "    op.execute('UPDATE fake_audit_probe SET x = 1')\n",
            encoding="utf-8",
        )
        try:
            code, out = _run_audit()
            assert code == 0, f"migrations are exempt by category: {out}"
        finally:
            path.unlink(missing_ok=True)
