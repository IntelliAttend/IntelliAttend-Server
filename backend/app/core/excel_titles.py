"""Excel sheet titles: sanitise illegal characters and de-duplicate.

API-012 / UI-023: ExcelJS and openpyxl both reject ``: \\ / ? * [ ]`` and
duplicate titles (case-insensitive). Section names and report names are
tenant-owned free text, so they must be normalised at the export boundary.
"""

import re

INVALID_SHEET_CHARS = re.compile(r"[:\\/?*\[\]]")


def safe_sheet_name(raw: str, used: set[str] | None = None) -> str:
    """Return a legal, unique (within ``used``) sheet title of <= 31 chars."""
    used = used if used is not None else set()
    base = (INVALID_SHEET_CHARS.sub("-", str(raw or ""))).strip()[:31] or "Sheet"
    name = base
    counter = 2
    while name.lower() in used:
        suffix = f" ({counter})"
        name = f"{base[: 31 - len(suffix)]}{suffix}"
        counter += 1
    used.add(name.lower())
    return name
