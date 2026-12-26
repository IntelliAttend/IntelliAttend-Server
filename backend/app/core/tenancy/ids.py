"""Tenant-scoped IDs for string primary keys.

Several legacy tables use a bare string primary key (``campuses.id``,
``departments.id``, ``programs.id``, ``sections.id``). When the value is derived
from a human code such as ``MAIN`` or ``CSE-AIML-A_2028`` it collides globally:
the second tenant cannot reuse its own natural code.

No schema migration is needed to fix new writes: keep ``code`` clean and give
the primary key a tenant-qualified value. Existing rows keep their legacy ids.
"""

from __future__ import annotations

from hashlib import sha1


def tenant_scoped_id(tenant_id: str, code: str, max_len: int = 20) -> str:
    """Return a deterministic, tenant-qualified id for a natural code.

    Short codes stay readable (``mrcet-clone:AIML``). Long ones fall back to a
    tenant-qualified digest so the result still fits the legacy column width.
    """
    raw = f"{tenant_id}:{code}"
    if len(raw) <= max_len:
        return raw
    digest = sha1(raw.encode("utf-8")).hexdigest()[:8]
    prefix = tenant_id[: max_len - 9]
    return f"{prefix}:{digest}"[:max_len]
