"""Rewrite unscoped ``select()`` calls as tenant-scoped ones.

``scope_select(stmt, model)`` adds the campus filter to a statement and
raises if no campus is on the stack. This rewrites::

    select(StudentProfile).where(...)

into::

    scope_select(select(StudentProfile), StudentProfile).where(...)

The filter is added to the statement before the caller's own ``.where()``
chains onto it, so the two conditions are ANDed - the same result, and the
campus filter cannot be forgotten by a later edit.

The rewrite replaces the **exact source segment** of each ``select()`` call,
so a multi-line select keeps its layout and nothing else in the file moves.
Every rewritten file is re-parsed before it is written; if it does not
parse, the file is left alone.

Run it dry first:

    python scripts/apply_scope_select.py --only api/
    python scripts/apply_scope_select.py --only api/ --apply
"""

from __future__ import annotations

import argparse
import ast
import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parent.parent
APP = BACKEND / "app"
MODELS = APP / "models"

# The platform console reads across tenants on purpose. Every such read is
# audited in platform_audit_events, and the module applies its own filters.
EXCLUDED_PREFIXES = (
    "modules/platform/",
    # This package IS the scoping machinery. It imports the repository,
    # so importing the repository back into it is circular; and its own
    # queries are explicitly filtered (or deliberately cross-tenant).
    "core/tenancy/",
)

# A file can opt out with this marker on a line of its own.
EXEMPT_MARKER = "# scope-exempt:"

IMPORT_LINE = "from app.core.tenancy.repository import scope_select"


def tenant_owned_models() -> set[str]:
    names: set[str] = set()
    for f in MODELS.glob("*.py"):
        src = f.read_text(encoding="utf-8-sig")
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.ClassDef):
                bases = {ast.unparse(b) for b in node.bases}
                if any("Base" in b for b in bases) and "institution_id" in src:
                    names.add(node.name)
    return names


def _find_unscoped(tree: ast.AST, owned: set[str]) -> list[tuple[ast.Call, str]]:
    """The select() calls that need wrapping, with the model to filter on."""
    already: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and ast.unparse(node.func).endswith("scope_select"):
            for arg in node.args:
                for child in ast.walk(arg):
                    already.add(id(child))

    found: list[tuple[ast.Call, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if ast.unparse(node.func) != "select" or not node.args:
            continue
        if id(node) in already:
            continue
        model = None
        for arg in node.args:
            name = ast.unparse(arg).split(".")[0]
            if name in owned:
                model = name
                break
        if model is not None:
            found.append((node, model))
    return found


def _insert_import(src: str, tree: ast.AST) -> str:
    """Add the scope_select import after the last top-level import.

    The position comes from the AST, not from a text search: a text search
    finds the *opening* line of a multi-line import and drops the new
    import inside its parentheses.
    """
    if IMPORT_LINE in src:
        return src

    last_end = 0
    for node in getattr(tree, "body", []):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            last_end = max(last_end, node.end_lineno or node.lineno)

    lines = src.splitlines(keepends=True)
    if last_end:
        lines.insert(last_end, IMPORT_LINE + "\n")
        return "".join(lines)

    # No imports at all: put it at the very top.
    return IMPORT_LINE + "\n\n" + src


def process(path: pathlib.Path, owned: set[str], apply: bool) -> tuple[int, str]:
    src = path.read_text(encoding="utf-8-sig")
    if EXEMPT_MARKER in src:
        return 0, "exempt"

    tree = ast.parse(src)
    targets = _find_unscoped(tree, owned)
    if not targets:
        return 0, ""

    # Replace from the end of the file backwards, so the offsets of the
    # earlier replacements stay valid.
    replacements: list[tuple[int, int, str]] = []
    for node, model in targets:
        segment = ast.get_source_segment(src, node)
        if segment is None:
            return 0, "no source segment"
        start = node.col_offset
        end = node.end_col_offset
        # get_source_segment returns the text; locate it by line/column.
        lines = src.splitlines(keepends=True)
        line_starts: list[int] = []
        pos = 0
        for line in lines:
            line_starts.append(pos)
            pos += len(line)
        abs_start = line_starts[node.lineno - 1] + start
        abs_end = line_starts[(node.end_lineno or node.lineno) - 1] + end
        original = src[abs_start:abs_end]
        if original != segment:
            # Fall back to the raw slice; they must agree.
            segment = original
        replacements.append((abs_start, abs_end, f"scope_select({segment}, {model})"))

    new_src = src
    for abs_start, abs_end, text in sorted(replacements, key=lambda r: -r[0]):
        new_src = new_src[:abs_start] + text + new_src[abs_end:]
    new_src = _insert_import(new_src, tree)

    try:
        ast.parse(new_src)
    except SyntaxError as exc:
        return len(targets), f"SYNTAX ERROR, not written: {exc}"

    # The import must be at module level. A local import inside one
    # function leaves every other function in the file with an undefined
    # name - and ruff would catch it, but only after the fact.
    for i, line in enumerate(new_src.splitlines(), start=1):
        if "scope_select" in line and line.lstrip().startswith("from app.core.tenancy"):
            if line[:1].isspace():
                return len(targets), f"IMPORT NOT AT MODULE LEVEL (line {i}), not written"

    if apply:
        path.write_text(new_src, encoding="utf-8")
    return len(targets), "applied" if apply else "would apply"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write the changes")
    parser.add_argument(
        "--only",
        action="append",
        default=[],
        help="only files under this path prefix (repeatable)",
    )
    args = parser.parse_args()
    apply = args.apply

    owned = tenant_owned_models()
    total = 0
    files = 0
    for f in sorted(APP.rglob("*.py")):
        if f.parent.name == "models":
            continue
        rel = f.relative_to(APP).as_posix()
        if any(rel.startswith(p) for p in EXCLUDED_PREFIXES):
            continue
        if args.only and not any(rel.startswith(p) for p in args.only):
            continue
        count, status = process(f, owned, apply)
        if count:
            total += count
            files += 1
            print(f"  {count:4d}  {rel}  [{status}]")

    print(f"\n{'applied' if apply else 'would apply'}: {total} select(s) in {files} file(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
