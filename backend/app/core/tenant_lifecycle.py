"""The tenant lifecycle — one state machine for a school's whole life.

Today a tenant is either `active`, `suspended` or `archived`, and nothing
between the first and the last is modelled. That is the whole gap. A school
signs up; the platform creates an `institutions` row and calls it `active`
in the same breath. It then spends weeks acquiring departments, terms,
timetables and people — during which the tenant is, to every other part of
the product, fully live. When the contract ends, `archived` flips a column
and the data stays exactly where it was, with no export, no retention
decision and no record of what was removed.

This module is the state machine that closes that gap.

The states
----------

    provisioning   the tenant exists; nothing has been configured yet
    configuring    structure, time and people are being set up
    validating     the readiness gate is being run
    active         live
    suspended      deliberately off; the data is intact
    exiting        offboarding is in progress
    archived       decommissioned; the data is retained per the policy

Two properties make this worth having.

**The auth path already fails closed on it.** `resolve_tenant_context()`
refuses any institution whose status is not `active` (context.py). So a
tenant in `provisioning` cannot be logged into — not by a policy that might
be forgotten, but by the same choke point that already refuses a suspended
tenant. Adding states to the vocabulary extends that refusal to every
state that is not `active`, for free, everywhere.

**Every move is declared.** A move that is not declared does not happen.
There is no `set_status` that will take a tenant from `archived` straight
back to `active`, because that would skip the entire onboarding gate.

What this module does NOT do
-----------------------------

It does not talk to the database. It is the vocabulary and the rules; the
service layer (`app/services/tenant_lifecycle_service.py`) applies them,
and the API layer (`app/modules/platform/lifecycle.py`) exposes them.

The readiness gate lives in `app/services/tenant_readiness.py` because it
has to look at the database, and a gate that has to look at the database
cannot be a constant.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

# ── the vocabulary ────────────────────────────────────────────────────────
# These are the values `institutions.status` may take. The CHECK constraint
# on the column is the authoritative list; this is the Python mirror of it,
# and `tests/architecture/test_sqlite_postgres_constraints.py` checks the
# two against each other so they cannot drift.
LIFECYCLE_STATES: Final[tuple[str, ...]] = (
    "provisioning",
    "configuring",
    "validating",
    "active",
    "suspended",
    "exiting",
    "archived",
)

#: The one state in which a tenant may be used. Everything else is refused
#: at the choke point.
LIVE_STATE: Final[str] = "active"

#: The archetype presets (INSTITUTION_MODEL.md §10). An archetype is a **seed
#: preset** - default hierarchy, grids, policies - never a code path. The
#: readiness gate refuses to let a tenant go live until one is chosen.
ARCHETYPES: Final[tuple[str, ...]] = (
    "k12_school",
    "engineering_college",
    "university",
    "coaching_center",
)

#: States from which no move is possible except an explicit reinstatement.
TERMINAL_STATES: Final[frozenset[str]] = frozenset({"archived"})

#: States in which the tenant exists but is not usable.
PRE_LIVE_STATES: Final[frozenset[str]] = frozenset(
    {"provisioning", "configuring", "validating"}
)

#: The states in which the tenant is OUT of service. Every move into one
#: of them must carry a reason: these are the decisions a school will ask
#: about years later ("why was we suspended in March?").
OFF_SERVICE_STATES: Final[frozenset[str]] = frozenset(
    {"suspended", "exiting", "archived"}
)


class LifecycleError(Exception):
    """Base class for lifecycle failures."""


class UnknownStateError(LifecycleError):
    """The state is not in the vocabulary."""


class IllegalTransitionError(LifecycleError):
    """The move is not declared for this state.

    Raised instead of silently doing nothing. A caller that asks for a move
    the machine does not declare has a bug, and the bug must be loud.
    """

    def __init__(self, current: str, action: str) -> None:
        self.current = current
        self.action = action
        legal = ", ".join(sorted(actions_from(current))) or "nothing"
        super().__init__(
            f"Action {action!r} is not legal from state {current!r}. "
            f"Legal actions here: {legal}."
        )


@dataclass(frozen=True)
class Transition:
    """One declared move."""

    from_state: str
    action: str
    to_state: str
    label: str
    #: When True, the move is refused unless the readiness gate passes.
    requires_readiness: bool = False
    #: When True, the move needs a reason recorded against it.
    requires_reason: bool = False
    #: The capability the actor must hold. None means "any platform admin".
    required_capability: str | None = None
    #: When True, the tenant may not be used after the move.
    #: (Every state except `active` already implies this; kept explicit so
    #: a reader does not have to derive it.)
    ends_tenant_life: bool = False


def _t(
    from_state: str,
    action: str,
    to_state: str,
    label: str,
    *,
    requires_readiness: bool = False,
    requires_reason: bool = False,
    required_capability: str | None = None,
) -> Transition:
    return Transition(
        from_state=from_state,
        action=action,
        to_state=to_state,
        label=label,
        requires_readiness=requires_readiness,
        requires_reason=requires_reason,
        required_capability=required_capability,
        ends_tenant_life=to_state != LIVE_STATE,
    )


# ── the declared moves ────────────────────────────────────────────────────
# (from_state, action) -> Transition. There is exactly one way out of every
# state except `active` and `suspended`, which have two.
TRANSITIONS: Final[dict[tuple[str, str], Transition]] = {
    ("provisioning", "begin_configuration"): _t(
        "provisioning",
        "begin_configuration",
        "configuring",
        "Start configuring the tenant",
    ),
    ("provisioning", "cancel"): _t(
        "provisioning",
        "cancel",
        "archived",
        "Cancel onboarding",
        requires_reason=True,
    ),
    ("configuring", "begin_validation"): _t(
        "configuring",
        "begin_validation",
        "validating",
        "Run the readiness gate",
    ),
    ("configuring", "activate"): _t(
        "configuring",
        "activate",
        "active",
        "Go live once platform readiness is met",
        requires_readiness=True,
    ),
    ("configuring", "cancel"): _t(
        "configuring",
        "cancel",
        "archived",
        "Cancel onboarding",
        requires_reason=True,
    ),
    ("validating", "activate"): _t(
        "validating",
        "activate",
        "active",
        "Go live",
        requires_readiness=True,
    ),
    ("validating", "reject"): _t(
        "validating",
        "reject",
        "configuring",
        "Send back for more work",
        requires_reason=True,
    ),
    ("validating", "handover"): _t(
        "validating",
        "handover",
        "configuring",
        "Release credentials and begin internal setup",
        requires_reason=True,
    ),
    ("validating", "cancel"): _t(
        "validating",
        "cancel",
        "archived",
        "Cancel onboarding",
        requires_reason=True,
    ),
    ("active", "suspend"): _t(
        "active",
        "suspend",
        "suspended",
        "Suspend the tenant",
        requires_reason=True,
    ),
    ("active", "begin_exit"): _t(
        "active",
        "begin_exit",
        "exiting",
        "Begin offboarding",
        requires_reason=True,
    ),
    ("suspended", "resume"): _t(
        "suspended",
        "resume",
        "active",
        "Resume the tenant",
        requires_readiness=True,
    ),
    ("suspended", "begin_exit"): _t(
        "suspended",
        "begin_exit",
        "exiting",
        "Begin offboarding",
        requires_reason=True,
    ),
    ("exiting", "complete_exit"): _t(
        "exiting",
        "complete_exit",
        "archived",
        "Complete offboarding",
        requires_readiness=True,
        requires_reason=True,
    ),
    ("exiting", "abort_exit"): _t(
        "exiting",
        "abort_exit",
        "suspended",
        "Abort offboarding",
        requires_reason=True,
    ),
    ("archived", "reinstate"): _t(
        "archived",
        "reinstate",
        "provisioning",
        "Reinstate for re-onboarding",
        requires_reason=True,
    ),
}


# ── the readiness gate ────────────────────────────────────────────────────
# The onboarding steps, in the order the wizard does them
# (INSTITUTION_MODEL.md §10). Each one is a question the database can
# answer, so "is this tenant ready?" is a computation, not an opinion.
@dataclass(frozen=True)
class Step:
    """One readiness question."""

    key: str
    label: str
    #: Whether the step must pass before the tenant may go live.
    mandatory: bool = True
    #: What the operator has to do about it.
    remedy: str = ""


ONBOARDING_STEPS: Final[tuple[Step, ...]] = (
    Step(
        key="identity",
        label="Name, slug, timezone and a primary domain",
        remedy="Set the tenant's identity, or re-create it with the right slug.",
    ),
    Step(
        key="archetype",
        label="An archetype preset has been chosen",
        mandatory=False,  # non-blocking onboarding progress (G-02)
        remedy="Choose k12_school, engineering_college, university or coaching_center.",
    ),
    Step(
        key="modules",
        label="The platform console (admin_console) is enabled",
        remedy="Enable admin_console for this institution.",
    ),
    Step(
        key="admin_assigned",
        label="An institution admin or an organization owner is assigned",
        remedy="Assign an institution admin or an active organization owner.",
    ),
    # Academic operations are onboarding progress, not go-live blockers:
    # a Super Admin may activate a tenant before the school builds its
    # structure, calendar, people or timetable.
    Step(
        key="structure",
        label="A section exists under a program under a department",
        mandatory=False,  # non-blocking onboarding progress (G-02)
        remedy="Create the department, the program and at least one section.",
        mandatory=False,
    ),
    Step(
        key="time",
        label="An academic term exists",
        mandatory=False,  # non-blocking onboarding progress (G-02)
        remedy="Create the tenant's first academic term.",
        mandatory=False,
    ),
    Step(
        key="people",
        label="At least one staff account exists",
        mandatory=False,  # non-blocking onboarding progress (G-02)
        remedy="Import or create the tenant's first administrator.",
        mandatory=False,
    ),
    Step(
        key="timetable",
        label="At least one timetable slot exists",
        mandatory=False,  # non-blocking onboarding progress (G-02)
        remedy="Build or import the timetable, then publish version 1.",
        mandatory=False,
    ),
    Step(
        key="smoke",
        label="A faculty, a student and (if bought) a board each resolve",
        mandatory=False,  # non-blocking onboarding progress (G-02)
        remedy="Create the missing profile and publish the timetable.",
        mandatory=False,
    ),
    Step(
        key="statutory_pending",
        label="No unresolved pending statutory codes",
        remedy="Resolve pending UDISE/AISHE/affiliation codes via a v2 onboarding snapshot.",
    ),
)

STEP_KEYS: Final[tuple[str, ...]] = tuple(step.key for step in ONBOARDING_STEPS)


# ── the rules ─────────────────────────────────────────────────────────────

def is_known_state(state: str) -> bool:
    return state in LIFECYCLE_STATES


def actions_from(state: str) -> set[str]:
    """The actions legal from `state`."""
    if not is_known_state(state):
        raise UnknownStateError(
            f"{state!r} is not a lifecycle state. Known: {', '.join(LIFECYCLE_STATES)}."
        )
    return {action for (from_state, action) in TRANSITIONS if from_state == state}


def resolve_transition(current: str, action: str) -> Transition:
    """The declared move from `current` on `action`.

    Raises UnknownStateError for a state outside the vocabulary, and
    IllegalTransitionError for a move that is not declared. It never
    returns None: an undeclared move is an error, not a no-op.
    """
    if not is_known_state(current):
        raise UnknownStateError(
            f"{current!r} is not a lifecycle state. Known: {', '.join(LIFECYCLE_STATES)}."
        )
    transition = TRANSITIONS.get((current, action))
    if transition is None:
        raise IllegalTransitionError(current, action)
    return transition


def next_state(current: str, action: str) -> str:
    """The state a legal move lands in."""
    return resolve_transition(current, action).to_state


def is_live(state: str) -> bool:
    """Whether a tenant in this state may be used."""
    return state == LIVE_STATE


def is_terminal(state: str) -> bool:
    """Whether the state accepts no move except an explicit reinstatement."""
    return state in TERMINAL_STATES


def describe() -> dict[str, object]:
    """The machine, as data — for the platform console and for tests."""
    return {
        "states": list(LIFECYCLE_STATES),
        "live_state": LIVE_STATE,
        "terminal_states": sorted(TERMINAL_STATES),
        "transitions": [
            {
                "from": t.from_state,
                "action": t.action,
                "to": t.to_state,
                "label": t.label,
                "requires_readiness": t.requires_readiness,
                "requires_reason": t.requires_reason,
            }
            for t in sorted(TRANSITIONS.values(), key=lambda x: (x.from_state, x.action))
        ],
        "steps": [
            {
                "key": s.key,
                "label": s.label,
                "mandatory": s.mandatory,
                "remedy": s.remedy,
            }
            for s in ONBOARDING_STEPS
        ],
    }


__all__ = [
    "IllegalTransitionError",
    "LIFECYCLE_STATES",
    "LIVE_STATE",
    "LifecycleError",
    "ONBOARDING_STEPS",
    "PRE_LIVE_STATES",
    "STEP_KEYS",
    "TERMINAL_STATES",
    "TRANSITIONS",
    "Transition",
    "UnknownStateError",
    "actions_from",
    "describe",
    "is_known_state",
    "is_live",
    "is_terminal",
    "next_state",
    "resolve_transition",
]
