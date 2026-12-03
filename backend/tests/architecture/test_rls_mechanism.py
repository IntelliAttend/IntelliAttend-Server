"""
Row-Level Security — mechanism conformance.

These are CI gates, not unit tests. They assert that the row-level-security
backstop is wired the way the policies expect it to be wired.

The bug class they exist to catch is specific and has already happened here
twice:

1. The session hook used ``SET LOCAL app.current_user_id = :uid``.
   PostgreSQL's ``SET`` is a utility statement and does **not** accept bind
   parameters, so that is a syntax error; it aborts every statement in the
   transaction and every later query fails with "current transaction is
   aborted". SQLite — which the whole unit suite runs on — has no session
   variables, so nothing noticed.

2. A second, parallel mechanism (``app/core/rls.py``) sat beside the real
   one. It wrote context variables that **nothing read**, carried its own
   copy of the policy SQL, and looked authoritative while doing nothing.
   The `main.py` comment next to it said the listener was DISABLED, which
   was true of that dead module and false of the live one.

So the gate asserts three things: there is exactly ONE mechanism, it uses the
one form PostgreSQL accepts, and the variable names it writes are the names
the policy reads.

Run: pytest tests/architecture/test_rls_mechanism.py -v
"""

import re
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent.parent
APP = BACKEND / "app"
CORE = APP / "core"
MIGRATIONS = BACKEND / "alembic" / "versions"
SCRIPTS = BACKEND / "scripts"


def _read(path: Path) -> str:
    return path.read_text(errors="replace")


def _code(path: Path) -> str:
    """The file's executable code: docstrings and comments removed.

    The prose in this codebase deliberately quotes the broken forms it
    removed, so a gate that reads raw text would trip over its own
    documentation.
    """
    source = _read(path)
    source = re.sub(r'""".*?"""', "", source, flags=re.S)
    source = re.sub(r"'''.*?'''", "", source, flags=re.S)
    source = re.sub(r"#[^\n]*", "", source)
    return source


class TestSingleMechanism:
    """There must be exactly one way the tenant reaches PostgreSQL."""

    def test_no_second_rls_module(self):
        """`app/core/rls.py` is gone and must not come back.

        It duplicated the policy SQL, used the broken `SET LOCAL` form, and
        exposed `set_rls_context`, which wrote context variables that no
        reader consumed. A second mechanism is worse than none: it looks
        authoritative and disagrees with the live one.
        """
        assert not (CORE / "rls.py").exists(), (
            "app/core/rls.py is back. The live mechanism is "
            "app/core/tenant_session.py. If you need role-scoped policies, "
            "change the policy in a migration and the hook in "
            "app/core/tenant_session.py — do not add a parallel module."
        )

    def test_nothing_imports_a_removed_rls_module(self):
        offenders = []
        for path in APP.rglob("*.py"):
            if "__pycache__" in str(path):
                continue
            content = _read(path)
            if re.search(r"from\s+app\.core\.rls\b|import\s+app\.core\.rls\b", content):
                offenders.append(str(path.relative_to(BACKEND)))
        assert not offenders, "These files still import the removed app.core.rls:\n" + "\n".join(
            offenders
        )

    def test_the_hook_is_the_only_tenant_writer(self):
        """Only tenant_session.py may write the tenant session variable."""
        offenders = []
        pattern = re.compile(r"app\.current_institution_id")
        for path in APP.rglob("*.py"):
            if "__pycache__" in str(path):
                continue
            if path.name == "tenant_session.py":
                continue
            content = _code(path)
            # A docstring that mentions the variable is fine; a write is not.
            for match in pattern.finditer(content):
                line = content[: match.start()].count("\n") + 1
                line_text = content.splitlines()[line - 1]
                if "set_config" in line_text or "SET LOCAL" in line_text or "SET " in line_text:
                    offenders.append(f"{path.relative_to(BACKEND)}:{line}")
        assert not offenders, (
            "The tenant session variable is written outside "
            "app/core/tenant_session.py:\n" + "\n".join(offenders)
        )


class TestHookMechanics:
    """The hook must use the form PostgreSQL actually accepts."""

    def test_hook_uses_set_config_not_set_local(self):
        source = _read(CORE / "tenant_session.py")
        assert "set_config(" in source, (
            "The tenant hook must use set_config(name, value, true). "
            "PostgreSQL's SET is a utility statement and cannot take bind "
            "parameters: `SET LOCAL x = :p` is a syntax error that aborts "
            "the transaction."
        )
        # The docstring legitimately quotes the broken form; the code must not.
        code = "\n".join(line for line in source.splitlines() if not line.strip().startswith("#"))
        code_without_docstrings = re.sub(r'""".*?"""', "", code, flags=re.S)
        assert not re.search(r"SET\s+LOCAL", code_without_docstrings, re.IGNORECASE), (
            "The tenant hook still contains a `SET LOCAL` statement. "
            "Use set_config(..., is_local => true)."
        )

    def test_hook_is_registered_on_the_async_session(self):
        """The hook must be on the ASYNC session class.

        Registering on the sync `Session` is what broke it before: the
        application's sessions are async, so a sync-session listener never
        fires for them.
        """
        source = _read(CORE / "tenant_session.py")
        assert "AsyncSession.sync_session_class" in source, (
            "The tenant hook must be registered on "
            "AsyncSession.sync_session_class, not the sync Session."
        )

    def test_hook_is_installed_by_the_app(self):
        """Something must actually call install_tenant_session_hooks()."""
        callers = []
        for path in APP.rglob("*.py"):
            content = _read(path)
            if "install_tenant_session_hooks" in content and path.name != "tenant_session.py":
                callers.append(str(path.relative_to(BACKEND)))
        assert callers, (
            "Nothing calls install_tenant_session_hooks(). The hook is "
            "installed at import of app.core.database — keep that call."
        )

    def test_no_stale_disabled_notice(self):
        """`main.py` must not claim the listener is disabled.

        It was: the log line said so while the real hook was running. A
        false statement about a security control is worse than no statement.
        """
        source = _read(BACKEND / "main.py")
        assert "RLS session listener DISABLED" not in source, (
            "main.py still says the RLS session listener is DISABLED. It is "
            "not — app/core/tenant_session.py installs it. Remove the stale "
            "notice so nobody reads it and disables the real mechanism."
        )
        assert "install_rls_listener" not in source, (
            "main.py still references the removed install_rls_listener."
        )


class TestPolicyMatchesTheHook:
    """The variable the hook writes must be the variable the policy reads.

    This is the check that would have caught the rename that turns the
    backstop into a no-op: the policy compares
    `current_setting('app.current_institution_id', true)` and the hook
    writes `app.current_institution_id`. Change one without the other and
    every statement sees NULL, which is the fail-closed direction — the
    whole campus disappears rather than another campus appearing. It still
    has to be caught here rather than in production.
    """

    def _policy_source(self) -> str:
        candidates = sorted(MIGRATIONS.glob("*rls*.py"))
        assert candidates, "no RLS migration found"
        return "\n".join(_read(p) for p in candidates)

    def test_policy_reads_the_variable_the_hook_writes(self):
        hook = _read(CORE / "tenant_session.py")
        match = re.search(r'TENANT_VAR\s*=\s*"([^"]+)"', hook)
        assert match, "app/core/tenant_session.py does not declare TENANT_VAR"
        variable = match.group(1)

        policy = self._policy_source()
        assert variable in policy, (
            f"The policy does not read {variable!r}. The hook writes it and "
            "the policy reads a different name, so every row-level-security "
            "comparison sees NULL."
        )

    def test_policy_filters_on_institution_id(self):
        """The live policy is the institution filter, not the old permissive one."""
        policy = self._policy_source()
        assert (
            "institution_id = current_setting('app.current_institution_id'"
            in policy.replace(' "', "")
            or "institution_id = current_setting('app.current_institution_id', true)" in policy
        ), (
            "The RLS policy does not filter on institution_id. Migration "
            "0037's permissive policy (current_setting('app.current_user_role', "
            "true) != '') matches EVERY row; migration 0066 replaced it."
        )

    def test_the_role_variable_is_not_set_by_the_hook(self):
        """`app.current_user_role` must stay unset.

        While migration 0037's permissive policy exists, a non-empty role
        variable makes it match every row of every campus, because
        PostgreSQL ORs permissive policies together. The role variable is
        only safe once 0066 has dropped that policy.
        """
        source = _read(CORE / "tenant_session.py")
        writes_role = re.search(r"set_config\(\s*['\"]app\.current_user_role['\"]", source)
        assert not writes_role, (
            "The hook sets app.current_user_role. That re-arms migration "
            "0037's permissive policy, which matches every row."
        )

    def test_the_gate_checks_the_live_mechanism(self):
        """The onboarding gate must inspect the module that does the work."""
        source = _read(SCRIPTS / "onboarding_gate.py")
        assert "tenant_session" in source, (
            "The onboarding gate no longer looks at app/core/tenant_session.py. "
            "It was reading app/core/database.py for a string that lived in "
            "main.py, so the rls_backstop check could not fail."
        )
        assert "uses_set_config" in source, (
            "The onboarding gate must assert that the hook uses set_config."
        )


class TestNoBrokenSetLocalAnywhere:
    """`SET LOCAL <name> = :param` is a syntax error. It must not exist.

    PostgreSQL's `SET` is a utility statement. It does not accept bind
    parameters. The form aborts the transaction, and every later statement
    in it fails with "current transaction is aborted".

    This exact line lived in `app/core/database.py::get_session`, wrapped in
    an `except Exception` that logged at DEBUG. Twelve endpoints used that
    session. SQLite — which the unit suite runs on — has no session
    variables, so the statement never executed and no test saw it.
    """

    def test_no_set_local_with_a_bind_parameter(self):
        offenders = []
        # `SET LOCAL x = :y` — a colon after the assignment.
        pattern = re.compile(r"SET\s+LOCAL\s+[A-Za-z_.]+(\s*=\s*:[A-Za-z_])", re.IGNORECASE)
        for path in APP.rglob("*.py"):
            content = _read(path)
            code = re.sub(r'""".*?"""', "", content, flags=re.S)
            code = re.sub(r"#.*", "", code)
            for match in pattern.finditer(code):
                line = code[: match.start()].count("\n") + 1
                offenders.append(f"{path.relative_to(BACKEND)}:{line}")
        assert not offenders, (
            "`SET LOCAL ... = :param` is a syntax error in PostgreSQL and "
            "aborts the transaction. Use set_config(name, value, true):\n" + "\n".join(offenders)
        )

    def test_no_swallowed_rls_statement(self):
        """A failed `set_config` must not be swallowed.

        `app/core/database.py` used to catch the failure and log it at
        DEBUG. A transaction that failed is finished: every later statement
        in it fails too. Swallowing the error turns a hard failure into a
        silent one.

        A handler that re-raises is fine — that is the correct shape.
        """
        offenders = []
        for path in APP.rglob("*.py"):
            code = _code(path)
            if "set_config(" not in code and "SET LOCAL" not in code.upper():
                continue
            # An `except` block that ends in `raise` is not swallowing.
            for match in re.finditer(
                r"except\s+Exception[^\n]*:\s*\n((?:[ \t]+[^\n]*\n){0,6}?)",
                code,
            ):
                body = match.group(1)
                if "raise" in body:
                    continue
                if "logger" not in body and "logging" not in body:
                    continue
                line = code[: match.start()].count("\n") + 1
                offenders.append(f"{path.relative_to(BACKEND)}:{line}")
        assert not offenders, (
            "A tenant-variable statement is wrapped in a handler that "
            "swallows the exception. A failed statement aborts the "
            "transaction; it must not be hidden:\n" + "\n".join(offenders)
        )


class TestNoAmbiguousGetSession:
    """`get_session` must mean one thing.

    `app.core.database.get_session` is an async GENERATOR (use it with
    `async for`, or as a FastAPI dependency). `hydration_base.get_session`
    returned the session FACTORY, so callers wrote `get_session()()` — a
    double call that is a TypeError against the generator.

    Two helpers with the same name and different calling conventions is a
    trap: importing the wrong one fails at runtime, in production, on a
    path nobody unit-tested. The factory is now `session_maker`.
    """

    def test_hydration_base_exposes_session_maker_not_get_session(self):
        source = _read(APP / "services" / "common" / "hydration_base.py")
        assert "def session_maker(" in source, (
            "hydration_base must expose session_maker(), not get_session()."
        )
        assert not re.search(r"^def get_session\(", source, re.MULTILINE), (
            "hydration_base still defines get_session(). Two helpers with the "
            "same name and different calling conventions is a trap."
        )

    def test_no_double_call_remains(self):
        offenders = []
        for path in APP.rglob("*.py"):
            content = _read(path)
            code = re.sub(r'""".*?"""', "", content, flags=re.S)
            for match in re.finditer(r"get_session\(\)\(\)", code):
                line = code[: match.start()].count("\n") + 1
                offenders.append(f"{path.relative_to(BACKEND)}:{line}")
        assert not offenders, (
            "get_session()() remains. Against the async generator in "
            "app.core.database that is a TypeError; against the factory it "
            "was correct, which is exactly the ambiguity being removed:\n" + "\n".join(offenders)
        )
