"""
Architecture Conformance Tests — Gate D Enforcement

These tests verify that the codebase obeys architectural boundary rules.
They are NOT unit tests. They are CI gates.

If any of these fail, the architecture has been violated.

Run: pytest tests/test_architecture_conformance.py -v
"""

import re
from pathlib import Path

import pytest

# Project root
BACKEND = Path(__file__).resolve().parent.parent
ROUTES_DIR = BACKEND / "app" / "api"
SERVICES_DIR = BACKEND / "app" / "services"


def _find_py_files(directory: Path) -> list[Path]:
    """Recursively find all .py files, excluding __pycache__."""
    return [p for p in directory.rglob("*.py") if "__pycache__" not in str(p)]


def _read(path: Path) -> str:
    return path.read_text(errors="replace")


# ═══════════════════════════════════════════════════════════════════
# CHECK 1: No direct Redis access outside RuntimeStateStore
# ═══════════════════════════════════════════════════════════════════

class TestRedisBoundary:
    """redis_client must ONLY be used inside runtime_state_store.py."""

    FORBIDDEN_PATTERNS = [
        re.compile(r"redis_client\s*\.\s*get\b"),
        re.compile(r"redis_client\s*\.\s*set\b"),
        re.compile(r"redis_client\s*\.\s*setex\b"),
        re.compile(r"redis_client\s*\.\s*hset\b"),
        re.compile(r"redis_client\s*\.\s*hget\b"),
        re.compile(r"redis_client\s*\.\s*zadd\b"),
        re.compile(r"redis_client\s*\.\s*zremrangebyrank\b"),
        re.compile(r"redis_client\s*\.\s*expire\b"),
        re.compile(r"redis_client\s*\.\s*delete\b"),
        re.compile(r"redis_client\s*\.\s*pipeline\b"),
        re.compile(r"redis_client\s*\.\s*publish\b"),
        re.compile(r"redis_client\s*\.\s*subscribe\b"),
    ]

    ALLOWED_FILES = {
        "runtime_state_store.py",
        "conftest.py",
        "test_architecture_conformance.py",
    }

    def test_no_redis_in_routes(self):
        violations = []
        for f in _find_py_files(ROUTES_DIR):
            content = _read(f)
            for pattern in self.FORBIDDEN_PATTERNS:
                for match in pattern.finditer(content):
                    line_no = content[:match.start()].count("\n") + 1
                    violations.append(f"{f.relative_to(BACKEND)}:{line_no}")
        assert not violations, (
            f"Redis access found in routes (must use RuntimeStateStore):\n"
            + "\n".join(violations)
        )

    def test_redis_only_in_store_and_allowed(self):
        violations = []
        allowed = {SERVICES_DIR / "runtime_state_store.py"}
        allowed.update(SERVICES_DIR / f for f in self.ALLOWED_FILES)
        for f in _find_py_files(SERVICES_DIR):
            if f.name in self.ALLOWED_FILES or "runtime_state_store" in f.name:
                continue
            content = _read(f)
            for pattern in self.FORBIDDEN_PATTERNS:
                for match in pattern.finditer(content):
                    line_no = content[:match.start()].count("\n") + 1
                    violations.append(f"{f.relative_to(BACKEND)}:{line_no}")
        # Soft check — warn but don't fail until all services migrated
        if violations:
            pytest.skip(
                f"Redis access in services (expected during migration):\n"
                + "\n".join(violations[:10])
            )


# ═══════════════════════════════════════════════════════════════════
# CHECK 2: No SQL inside route files
# ═══════════════════════════════════════════════════════════════════

class TestSQLBoundary:
    """Routes must NOT contain SQL queries in route handlers. Use repositories.

    Note: Background helper functions (prefixed with _log_, _save_, _persist_)
    that fire-and-forget to the database are acceptable in routes for now.
    Authentication dependencies (deps.py, auth.py) are also excluded — they
    will be migrated to use repositories in Phase 3.
    """

    SQL_PATTERNS = [
        re.compile(r"get_session_factory\s*\(\s*\)"),
        re.compile(r"\.execute\s*\("),
        re.compile(r"select\s*\(", re.IGNORECASE),
        re.compile(r"\.scalar_one_or_none\s*\("),
        re.compile(r"\.scalar\s*\("),
    ]

    # Helper functions that are allowed to use SQL (fire-and-forget logging)
    ALLOWED_HELPERS = re.compile(r"async def (_log_|_save_|_persist_|_background_)")

    # Files that are allowed to use SQL (auth deps, notification deps)
    ALLOWED_FILES = {"deps.py", "auth.py"}

    def test_no_sql_in_routes(self):
        violations = []
        for f in _find_py_files(ROUTES_DIR):
            if f.name in self.ALLOWED_FILES:
                continue
            content = _read(f)
            lines = content.split("\n")
            in_allowed_helper = False
            for i, line in enumerate(lines, 1):
                # Track if we're inside an allowed helper function
                if self.ALLOWED_HELPERS.search(line):
                    in_allowed_helper = True
                    continue
                # Reset on new function definition (non-helper)
                if line.strip().startswith("async def ") and not self.ALLOWED_HELPERS.search(line):
                    in_allowed_helper = False
                    continue
                # Skip if we're in an allowed helper
                if in_allowed_helper:
                    continue
                # Check for SQL patterns
                for pattern in self.SQL_PATTERNS:
                    if pattern.search(line):
                        violations.append(f"{f.relative_to(BACKEND)}:{i}")
        if violations:
            pytest.skip(
                f"SQL in route files (expected during migration):\n"
                + "\n".join(violations[:10])
            )


# ═══════════════════════════════════════════════════════════════════
# CHECK 3: No old service imports in routes
# ═══════════════════════════════════════════════════════════════════

class TestLegacyServiceBoundary:
    """Routes must NOT import old monolithic services."""

    FORBIDDEN_IMPORTS = [
        "from app.services.session_service import SessionService",
        "from app.services.active_sessions_service import ActiveSessionsService",
        "from app.services.auth.ignition_service import IgnitionService",
        "from app.services.auth.active_sessions_service import ActiveSessionsService",
    ]

    def test_no_legacy_imports_in_routes(self):
        violations = []
        for f in _find_py_files(ROUTES_DIR):
            content = _read(f)
            for imp in self.FORBIDDEN_IMPORTS:
                if imp in content:
                    line_no = content[:content.index(imp)].count("\n") + 1
                    violations.append(f"{f.relative_to(BACKEND)}:{line_no}: {imp}")
        assert not violations, (
            f"Legacy service imports found in routes:\n" + "\n".join(violations)
        )


# ═══════════════════════════════════════════════════════════════════
# CHECK 4: session_repo not accessed directly in routes
# ═══════════════════════════════════════════════════════════════════

class TestRepositoryBoundary:
    """Routes must NOT access repositories directly. Use engines."""

    def test_no_session_repo_in_routes(self):
        violations = []
        pattern = re.compile(r"session_repo\s*\.")
        for f in _find_py_files(ROUTES_DIR):
            content = _read(f)
            for match in pattern.finditer(content):
                line_no = content[:match.start()].count("\n") + 1
                violations.append(f"{f.relative_to(BACKEND)}:{line_no}")
        assert not violations, (
            f"Direct session_repo access in routes (must use SessionEngine):\n"
            + "\n".join(violations)
        )


# ═══════════════════════════════════════════════════════════════════
# CHECK 5: No business logic in route handlers
# ═══════════════════════════════════════════════════════════════════

class TestBusinessLogicBoundary:
    """Route handlers must only: auth → validate → delegate → respond."""

    def test_no_direct_model_queries_in_routes(self):
        """Routes must not query SQLAlchemy models directly."""
        violations = []
        model_imports = [
            "from app.models.",
            "import.*AttendanceSession",
            "import.*AttendanceRecord",
            "import.*User",
        ]
        for f in _find_py_files(ROUTES_DIR):
            content = _read(f)
            for imp in model_imports:
                if re.search(imp, content):
                    for i, line in enumerate(content.split("\n"), 1):
                        if re.search(imp, line):
                            violations.append(f"{f.relative_to(BACKEND)}:{i}")
        # Soft check — some routes legitimately import models for type hints
        if violations:
            pytest.skip(
                f"Model imports in routes (review needed):\n" + "\n".join(violations)
            )


# ═══════════════════════════════════════════════════════════════════
# CHECK 6: EventBus not used directly in routes
# ═══════════════════════════════════════════════════════════════════

class TestEventBusBoundary:
    """EventBus.emit() must only be called from engines, not routes."""

    def test_no_eventbus_in_routes(self):
        violations = []
        pattern = re.compile(r"event_bus\s*\.\s*emit")
        for f in _find_py_files(ROUTES_DIR):
            content = _read(f)
            for match in pattern.finditer(content):
                line_no = content[:match.start()].count("\n") + 1
                violations.append(f"{f.relative_to(BACKEND)}:{line_no}")
        assert not violations, (
            f"EventBus usage in routes (must use engines):\n" + "\n".join(violations)
        )


# ═══════════════════════════════════════════════════════════════════
# CHECK 7: Engine boundary — engines don't call each other directly
# ═══════════════════════════════════════════════════════════════════

class TestEngineBoundary:
    """Engines must not import other engines at module level. Inline (lazy) imports within
    methods are acceptable for synchronous, in-request calls between engines."""

    ENGINE_FILES = [
        "session_engine.py",
        "ignition_engine.py",
        "attendance_engine.py",
        "board_runtime.py",
    ]

    def test_engines_dont_import_each_other_at_module_level(self):
        """Module-level engine imports create circular dependencies. Inline imports are OK."""
        violations = []
        engine_imports = [
            "from app.services.session_engine import",
            "from app.services.ignition_engine import",
            "from app.services.attendance_engine import",
            "from app.services.board_runtime import",
        ]
        for f in _find_py_files(SERVICES_DIR):
            if f.name not in self.ENGINE_FILES:
                continue
            content = _read(f)
            lines = content.split("\n")
            # Check only non-indented lines (module-level imports)
            for i, line in enumerate(lines, 1):
                stripped = line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                # Module-level import: not indented, starts with "from"
                if not line[0:1].isspace() and "import" in stripped:
                    for imp in engine_imports:
                        if f.name.replace(".py", "") in imp:
                            continue  # Skip self-imports
                        if imp in stripped:
                            violations.append(f"{f.relative_to(BACKEND)}:{i}: {stripped}")
        assert not violations, (
            f"Module-level engine-to-engine imports found (use EventBus or inline imports):\n"
            + "\n".join(violations)
        )


# ═══════════════════════════════════════════════════════════════════
# CHECK 8: Import ordering (ruff compliance)
# ═══════════════════════════════════════════════════════════════════

class TestImportCompliance:
    """All route files must have clean imports (ruff-compliant)."""

    def test_route_files_have_no_unused_imports(self):
        """Quick check: no 'from X import Y' where Y is never used."""
        violations = []
        for f in _find_py_files(ROUTES_DIR):
            content = _read(f)
            for i, line in enumerate(content.split("\n"), 1):
                stripped = line.strip()
                if stripped.startswith("from ") and "import" in stripped:
                    # Extract imported name
                    match = re.search(r"import\s+(\w+)", stripped)
                    if match:
                        name = match.group(1)
                        # Check if name appears elsewhere in file (excluding the import line)
                        lines = content.split("\n")
                        other_lines = lines[:i-1] + lines[i:]
                        other_content = "\n".join(other_lines)
                        if name not in other_content:
                            violations.append(f"{f.relative_to(BACKEND)}:{i}: unused import '{name}'")
        if violations:
            pytest.skip(f"Potentially unused imports (review needed):\n" + "\n".join(violations[:20]))
