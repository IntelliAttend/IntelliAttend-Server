"""Scope chains for inherit-with-override resolution.

The kernel does not yet resolve a section's ancestors from the structure
graph, so callers pass an explicit chain ordered most-specific-first. The
institution scope is always appended as the final fallback.
"""

from __future__ import annotations

from dataclasses import dataclass

SCOPE_RANK = {
    "institution": 0,
    "campus": 1,
    "department": 2,
    "program": 3,
    "section": 4,
}


@dataclass(frozen=True)
class ScopeRef:
    scope_type: str
    scope_id: str | None = None

    def __post_init__(self) -> None:
        if self.scope_type not in SCOPE_RANK:
            raise ValueError(f"Unknown scope_type: {self.scope_type!r}")


def scope_chain(scopes: tuple[ScopeRef, ...] | list[ScopeRef]) -> tuple[ScopeRef, ...]:
    chain = list(scopes)
    if not any(s.scope_type == "institution" for s in chain):
        chain.append(ScopeRef("institution"))
    # Stable sort: caller order wins between scopes of equal rank.
    return tuple(sorted(chain, key=lambda s: SCOPE_RANK[s.scope_type], reverse=True))
