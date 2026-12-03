"""Time & Calendar kernel — the single authority for academic time.

Layered resolvers, all tenant-scoped and clock-injectable:

- :mod:`clock` — tenant-local instants, dates, weekdays and minutes
- :mod:`terms` — which academic term is active on a date
- :mod:`calendar` — what kind of day a date is, including scope overrides
  and ``follows_day`` substitution
- :mod:`patterns` — working week + period grid for a scope
- :mod:`sessions` — is a class live right now?

All clocks come through :class:`Clock`; business logic must not call the
platform clock directly. Pass a fixed clock in tests and an explicit
``tenant_id``.
"""

from app.core.timekernel.actions import (
    CALENDAR_ACTIONS,
    ActionSpec,
    validate_action_payload,
)
from app.core.timekernel.calendar import CalendarResolver, EffectiveDay
from app.core.timekernel.clock import (
    Clock,
    clock_for_timezone,
    context_clock,
    server_time_payload,
    time_to_minutes,
    validate_timezone,
)
from app.core.timekernel.engine import CalendarEngine, DayProfile, DeclarationInfo
from app.core.timekernel.patterns import PatternInfo, TimePatternResolver
from app.core.timekernel.policy import SessionPolicy
from app.core.timekernel.registry import (
    CATEGORIES,
    IMPACT_PRECEDENCE,
    TeachingImpact,
    authority_for,
    validate_payload,
)
from app.core.timekernel.reports import ReportContext, ReportContextResolver
from app.core.timekernel.scopes import ScopeRef, scope_chain
from app.core.timekernel.sessions import (
    SessionWindowResolver,
    SlotRef,
    WindowDecision,
)
from app.core.timekernel.terms import TermInfo, TermResolver

__all__ = [
    "ActionSpec",
    "CALENDAR_ACTIONS",
    "CATEGORIES",
    "CalendarEngine",
    "CalendarResolver",
    "Clock",
    "DayProfile",
    "DeclarationInfo",
    "EffectiveDay",
    "IMPACT_PRECEDENCE",
    "TeachingImpact",
    "PatternInfo",
    "ReportContext",
    "ReportContextResolver",
    "ScopeRef",
    "SessionPolicy",
    "SessionWindowResolver",
    "SlotRef",
    "TermInfo",
    "TermResolver",
    "TimePatternResolver",
    "WindowDecision",
    "authority_for",
    "clock_for_timezone",
    "context_clock",
    "server_time_payload",
    "scope_chain",
    "time_to_minutes",
    "validate_action_payload",
    "validate_payload",
    "validate_timezone",
]
