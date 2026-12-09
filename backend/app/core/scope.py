"""Scope chain - how a tenant's configuration resolves down the tree.

The platform model (INSTITUTION_MODEL.md §4) is:

    platform default
      └── institution
           └── campus
                └── department
                     └── program
                          └── section / group

A value set at a more specific level wins. That is how one campus runs six
periods and another runs eight, or one department works Saturdays, without a
code branch.

Two things live here:

  :func:`scope_chain` builds the ordered list of (scope_type, scope_id) pairs
  that the settings resolver walks, most specific first.

  :func:`fiscal_year` computes the fiscal/academic year label from the
  tenant's own fiscal-year start month - not a hardcoded April.

The scope chain is also what document numbering is scoped by, so a campus
that runs its own receipt series gets one automatically.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from app.core.constants import DEFAULT_FISCAL_START_MONTH
from app.core.settings import SettingScope


@dataclass(frozen=True)
class Scope:
    """One level of the chain."""

    scope_type: SettingScope
    scope_id: str | None

    def as_pair(self) -> tuple[str, str | None]:
        return (self.scope_type.value, self.scope_id)


def scope_chain(
    *,
    institution_id: str | None = None,
    campus_id: str | None = None,
    department_id: str | None = None,
    program_id: str | None = None,
    section_id: str | None = None,
) -> list[tuple[str, str | None]]:
    """Build the ordered scope chain, most specific first.

    The order is fixed by the model, not by which ids happen to be present:
    a section always beats a program, which always beats a department.

    The institution level carries ``None`` as its scope id: the institution is
    already identified by ``institution_id`` on every row, so storing it
    again in ``scope_id`` would only create a second place to get it wrong.
    """
    levels: list[Scope] = [
        Scope(SettingScope.SECTION, section_id),
        Scope(SettingScope.PROGRAM, program_id),
        Scope(SettingScope.DEPARTMENT, department_id),
        Scope(SettingScope.CAMPUS, campus_id),
        Scope(SettingScope.INSTITUTION, None),
    ]
    if not institution_id:
        # No institution means no institution-scoped level at all.
        levels = levels[:-1]
    return [scope.as_pair() for scope in levels if scope.scope_id is not None or scope.scope_type is SettingScope.INSTITUTION]


def numbering_scope(campus_id: str | None) -> str:
    """The scope chain string a document series is keyed by.

    ``campus:1`` when the tenant numbers per campus, ``institution`` when it
    numbers centrally.
    """
    return f"campus:{campus_id}" if campus_id else "institution"


def fiscal_year(
    today: date | None = None, start_month: int = DEFAULT_FISCAL_START_MONTH
) -> str:
    """The fiscal year label a date falls in, as ``YYYY-YY``.

    ``start_month`` is the tenant's own fiscal-year start month. The platform
    default comes from :data:`DEFAULT_FISCAL_START_MONTH`; callers that know the
    tenant pass ``get_setting('fiscal_year_start_month')`` explicitly. The year
    turns over in that month, so a date in June 2027 with a July start belongs
    to 2026-27.
    """
    if today is None:
        from app.core.time import today as _today

        today = _today()
    if not 1 <= start_month <= 12:
        raise ValueError("start_month must be between 1 and 12")

    if today.month >= start_month:
        start_year = today.year
    else:
        start_year = today.year - 1
    return f"{start_year}-{str(start_year + 1)[-2:]}"


def academic_year_label(
    today: date | None = None, start_month: int = DEFAULT_FISCAL_START_MONTH
) -> str:
    """Alias for :func:`fiscal_year`, named for the school context."""
    return fiscal_year(today=today, start_month=start_month)


__all__ = [
    "Scope",
    "academic_year_label",
    "fiscal_year",
    "numbering_scope",
    "scope_chain",
]
