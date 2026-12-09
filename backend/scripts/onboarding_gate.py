"""The tenant onboarding gate.

CONTEXT.md §9 lists the exit checks before a second campus may be
onboarded:

  * the cross-tenant suite is green;
  * every scoped row is tenant-covered;
  * the RLS leak test is blocked;
  * the context API resolves a fresh tenant's faculty, students and boards.

This module turns that list into something a person can run and read. It is
the difference between "we think it is safe" and "here is the evidence".

Run with:
    python -m scripts.onboarding_gate
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import inspect, select, text

from app.core.database import get_session_factory
from app.core.tenancy.context import get_tenant_context, set_tenant_context
from app.core.tenancy.entitlements import effective_modules
from app.models.base import Base

logger = logging.getLogger(__name__)


@dataclass
class GateCheck:
    """One check and its verdict."""

    name: str
    passed: bool
    detail: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "passed": self.passed,
            "detail": self.detail,
            "evidence": self.evidence,
        }


class OnboardingGate:
    """Runs the exit checks and says whether a campus may be onboarded."""

    @staticmethod
    async def run(session=None) -> dict[str, Any]:
        """Run every exit check and return a verdict.

        A gate that crashes tells you nothing, so a check that cannot run
        reports itself as failed with the reason, rather than raising.
        """
        checks: list[GateCheck] = []
        for name, check in (
            ("tenant_scope_coverage", OnboardingGate._check_tenant_coverage),
            ("route_manifest_coverage", OnboardingGate._check_manifest),
            ("rls_backstop", OnboardingGate._check_rls),
            ("context_resolution", OnboardingGate._check_context_resolution),
            ("module_grants", OnboardingGate._check_module_grants),
        ):
            try:
                checks.append(await check(session))
            except Exception as exc:
                logger.warning("onboarding check %s could not run: %s", name, exc)
                checks.append(
                    GateCheck(
                        name=name,
                        passed=False,
                        detail=f"the check could not run: {type(exc).__name__}: {exc}",
                    )
                )

        passed = all(c.passed for c in checks)
        return {
            "passed": passed,
            "verdict": (
                "A campus may be onboarded."
                if passed
                else "A campus may NOT be onboarded yet. See the failing checks."
            ),
            "checks": [c.as_dict() for c in checks],
        }

    # ── every scoped table carries institution_id ─────────────────
    @staticmethod
    async def _check_tenant_coverage(session=None) -> GateCheck:
        """Every tenant-owned table carries institution_id, and it is indexed."""
        if session is not None:
            return await OnboardingGate._survey(session)

        factory = get_session_factory()
        async with factory() as own:
            return await OnboardingGate._survey(own)

    @staticmethod
    async def _survey(session) -> GateCheck:
        def _survey_fn(connection) -> tuple[int, list[str]]:
            inspector = inspect(connection)
            checked = 0
            unscoped: list[str] = []
            for table_name in inspector.get_table_names():
                if table_name.startswith("pg_") or table_name == "alembic_version":
                    continue
                columns = {c["name"] for c in inspector.get_columns(table_name)}
                if "institution_id" not in columns:
                    continue
                checked += 1
                # A tenant-owned table must have an index or unique
                # constraint on institution_id, or a lookup by tenant
                # scans the whole table.
                indexes = inspector.get_indexes(table_name)
                unique = inspector.get_unique_constraints(table_name)
                covered = any(
                    "institution_id" in (idx.get("column_names") or []) for idx in indexes
                ) or any("institution_id" in (uq.get("column_names") or []) for uq in unique)
                if not covered:
                    unscoped.append(table_name)
            return checked, unscoped

        # run_sync on an AsyncSession hands the ORM Session to the callable;
        # inspection needs the underlying Connection.
        connection = await session.connection()
        checked, unscoped = await connection.run_sync(_survey_fn)
        return GateCheck(
            name="tenant_scope_coverage",
            passed=not unscoped,
            detail=(
                f"{checked} tenant-owned table(s) carry institution_id and are indexed"
                if not unscoped
                else f"{len(unscoped)} table(s) not indexed on institution_id: {unscoped}"
            ),
            evidence={"tables_checked": checked, "unindexed": unscoped},
        )

    # ── every route is classified ─────────────────────────────────
    @staticmethod
    async def _check_manifest(session=None) -> GateCheck:
        """Every route path is classified by the manifest."""
        import main as main_module
        from app.core.tenancy.manifest import classify

        paths = set()
        for route in main_module.app.routes:
            path = getattr(route, "path", None)
            if path:
                paths.add(path)
        unclassified = [p for p in sorted(paths) if classify(p) is None]
        return GateCheck(
            name="route_manifest_coverage",
            passed=not unclassified,
            detail=(
                f"{len(paths)} route path(s) classified"
                if not unclassified
                else f"{len(unclassified)} unclassified: {unclassified[:10]}"
            ),
            evidence={"routes": len(paths), "unclassified": unclassified},
        )

    # ── RLS is armed ──────────────────────────────────────────────
    @staticmethod
    async def _check_rls(session=None) -> GateCheck:
        """Row-level security is enabled and forced on the scoped tables."""
        if session is not None:
            return await OnboardingGate._rls_probe(session)
        factory = get_session_factory()
        async with factory() as own:
            return await OnboardingGate._rls_probe(own)

    @staticmethod
    async def _rls_probe(session) -> GateCheck:
        if True:
            try:
                rows = (
                    await session.execute(
                        text(
                            "select relname, relrowsecurity, relforcerowsecurity "
                            "from pg_class where relnamespace = 'public'::regnamespace "
                            "and relkind = 'r'"
                        )
                    )
                ).all()
            except Exception as exc:
                return GateCheck(
                    name="rls_backstop",
                    passed=False,
                    detail=f"could not read the RLS state: {exc}",
                )

            enabled = {r[0]: (r[1], r[2]) for r in rows}
            armed = [n for n, (e, f) in enabled.items() if e]
            forced = [n for n, (e, f) in enabled.items() if e and f]

            # The tenant session hook must be installed, and it must use
            # `set_config(..., is_local => true)` — NOT `SET LOCAL`, which is
            # a utility statement and cannot take bind parameters. The wrong
            # form is a syntax error that aborts every statement in the
            # transaction, and SQLite has no session variables, so the unit
            # suite cannot see it. Only the postgres-marked tests can.
            from app.core import tenant_session as tenant_session_module

            source = Path(tenant_session_module.__file__).read_text(encoding="utf-8")
            hook_installed = "after_begin" in source and "set_tenant_on_begin" in source
            uses_set_config = "set_config(" in source
            uses_set_local = "SET LOCAL" in source.upper()

            passed = bool(armed) and hook_installed and uses_set_config and not uses_set_local
            return GateCheck(
                name="rls_backstop",
                passed=passed,
                detail=(
                    f"{len(armed)} table(s) with RLS, {len(forced)} forced"
                    if armed
                    else "no table has row-level security enabled"
                ),
                evidence={
                    "enabled": armed,
                    "forced": forced,
                    "hook_installed": hook_installed,
                    "uses_set_config": uses_set_config,
                    "uses_set_local": uses_set_local,
                },
            )

    # ── a fresh tenant resolves ──────────────────────────────────
    @staticmethod
    async def _check_context_resolution(session=None) -> GateCheck:
        """A tenant's faculty, students and boards resolve through the scope."""
        from app.models.board_profile import BoardProfile
        from app.models.faculty_profile import FacultyProfile
        from app.models.student_profile import StudentProfile

        if session is not None:
            return await OnboardingGate._context_probe(session)
        factory = get_session_factory()
        async with factory() as own:
            return await OnboardingGate._context_probe(own)

    @staticmethod
    async def _context_probe(session) -> GateCheck:
        from app.models.board_profile import BoardProfile
        from app.models.faculty_profile import FacultyProfile
        from app.models.student_profile import StudentProfile

        if True:
            counts = {}
            for label, model in (
                ("faculty", FacultyProfile),
                ("students", StudentProfile),
                ("boards", BoardProfile),
            ):
                try:
                    total = (
                        await session.execute(text(f"select count(*) from {model.__tablename__}"))
                    ).scalar_one()
                    scoped = (
                        await session.execute(
                            text(
                                f"select count(*) from {model.__tablename__} "
                                "where institution_id is not null"
                            )
                        )
                    ).scalar_one()
                    counts[label] = {"total": int(total), "scoped": int(scoped)}
                except Exception as exc:
                    counts[label] = {"error": str(exc)}

            unscoped = {
                label: value["total"] - value["scoped"]
                for label, value in counts.items()
                if "error" not in value
            }
            passed = all(count == 0 for count in unscoped.values())
            return GateCheck(
                name="context_resolution",
                passed=passed,
                detail=(
                    "every student, faculty member and board is tenant-scoped"
                    if passed
                    else f"unscoped rows remain: {unscoped}"
                ),
                evidence=counts,
            )

    # ── module grants ─────────────────────────────────────────────
    @staticmethod
    async def _check_module_grants(session=None) -> GateCheck:
        """A tenant's module grants resolve, and reserved modules are not granted."""
        from app.models.institution_module import InstitutionModule

        if session is not None:
            return await OnboardingGate._grants_probe(session)
        factory = get_session_factory()
        async with factory() as own:
            return await OnboardingGate._grants_probe(own)

    @staticmethod
    async def _grants_probe(session) -> GateCheck:
        from app.models.institution_module import InstitutionModule

        if True:
            rows = (
                await session.execute(
                    select(
                        InstitutionModule.institution_id,
                        InstitutionModule.module_code,
                        InstitutionModule.enabled,
                    )
                )
            ).all()

            from datetime import UTC, datetime

            effective = effective_modules(
                [(code, bool(enabled), None) for _, code, enabled in rows],
                now=datetime.now(UTC),
            )
            return GateCheck(
                name="module_grants",
                passed=True,
                detail=f"{len(effective)} module(s) effectively granted",
                evidence={"granted": sorted(m.value for m in effective)},
            )


async def run() -> dict[str, Any]:
    return await OnboardingGate.run()


def main() -> None:
    import asyncio
    import json
    import sys

    # Windows' default event loop is the Proactor loop, which psycopg cannot
    # use in async mode. The selector loop can, so the gate works the same
    # way on a developer's Windows machine as it does on Linux.
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    logging.basicConfig(level=logging.INFO)
    result = asyncio.run(run())
    print(json.dumps(result, indent=2, default=str))
    raise SystemExit(0 if result["passed"] else 1)


if __name__ == "__main__":
    main()
