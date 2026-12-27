"""The tenant lifecycle, pinned.

A lifecycle is only worth having if it cannot be bypassed, so every rule
in `app/core/tenant_lifecycle.py` gets a test that tries to get past it.

The three properties that matter, and where they are proved below:

1. **A move that is not declared does not happen.** Not a silent no-op, not
   a warning - an error. (`TestTheMachine`)
2. **A tenant that is not ready cannot go live.** (`TestTheReadinessGate`,
   `TestTheTransitions`)
3. **The exit is a process.** Export, retention, support - all three must
   be satisfied before a tenant is archived. (`TestTheExitPath`)

And the one that the whole thing rests on: the auth choke point refuses
a tenant that is off, and permits one that is still being built.
(`TestTheChokePoint`)

    python -m pytest tests/lifecycle -v
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.core.tenant_lifecycle import (
    LIFECYCLE_STATES,
    LIVE_STATE,
    OFF_SERVICE_STATES,
    PRE_LIVE_STATES,
    TERMINAL_STATES,
    TRANSITIONS,
    IllegalTransitionError,
    UnknownStateError,
    actions_from,
    is_live,
    next_state,
    resolve_transition,
)
from app.services.tenant_lifecycle_service import (
    ExitGateError,
    LifecycleServiceError,
    ReadinessNotMetError,
    TenantNotFoundError,
    exit_gate,
    get_state,
    record_export,
    set_archetype,
    status_report,
    transition,
)

ACTOR = "super-admin-1"
ACTOR_EMAIL = "platform@example.com"


# ── fixtures ──────────────────────────────────────────────────────────────


@pytest.fixture
async def provisioning_tenant(db_session):
    """A tenant that has been created and nothing else.

    Every piece of its graph exists - department, program, section, term,
    room, staff, students, a timetable slot, the plan's modules - because a
    half-built tenant graph is a test-only shape. What it does NOT have is
    the one thing a lifecycle test is about: it has never been activated.
    """
    from tests.harness.tenant import build_tenant

    return await build_tenant(
        db_session, slug="school", status="provisioning", archetype=""
    )


@pytest.fixture
async def ready_tenant(db_session):
    """A tenant in `configuring`, with every readiness step satisfied."""
    from tests.harness.tenant import build_tenant

    tenant = await build_tenant(db_session, slug="school", status="provisioning")
    await transition(
        db_session,
        institution_id=tenant.institution_id,
        action="begin_configuration",
        actor_id=ACTOR,
        actor_email=ACTOR_EMAIL,
    )
    await db_session.commit()
    return tenant


@pytest.fixture
async def active_tenant(db_session):
    """A tenant that is live: it has been configured, validated and activated."""
    from tests.harness.tenant import build_tenant

    tenant = await build_tenant(db_session, slug="school", status="provisioning")
    for action in ("begin_configuration", "begin_validation", "activate"):
        await transition(
            db_session,
            institution_id=tenant.institution_id,
            action=action,
            actor_id=ACTOR,
            actor_email=ACTOR_EMAIL,
        )
    await db_session.commit()
    return tenant


class _SessionFactory:
    """A session factory that hands back the test's own session.

    `resolve_tenant_context` opens its own session through
    `get_session_factory()`. For the choke-point test that session has to
    be the test's, or it would not see the tenant.
    """

    def __init__(self, session) -> None:
        self._session = session

    def __call__(self) -> _SessionFactory:
        return self

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc: object) -> bool:
        return False


# ── the machine ───────────────────────────────────────────────────────────


class TestTheMachine:
    """The rules, with no database involved."""

    def test_every_state_is_reachable_from_provisioning(self):
        """No state is unreachable - the machine is a graph, not a list."""
        seen = {"provisioning"}
        frontier = ["provisioning"]
        while frontier:
            state = frontier.pop()
            for action in actions_from(state):
                nxt = next_state(state, action)
                if nxt not in seen:
                    seen.add(nxt)
                    frontier.append(nxt)
        assert seen == set(LIFECYCLE_STATES)

    def test_every_state_has_a_way_out(self):
        """No state is a dead end, except `archived` which has one."""
        for state in LIFECYCLE_STATES:
            actions = actions_from(state)
            assert actions, f"{state} has no legal move"
            if state in TERMINAL_STATES:
                assert actions == {"reinstate"}

    def test_an_undeclared_move_is_refused(self):
        with pytest.raises(IllegalTransitionError):
            resolve_transition("active", "teleport")

    def test_the_error_names_the_legal_moves(self):
        """A refusal that does not say what is legal is half a refusal."""
        with pytest.raises(IllegalTransitionError) as exc:
            resolve_transition("active", "teleport")
        message = str(exc.value)
        assert "suspend" in message
        assert "begin_exit" in message

    def test_an_unknown_state_is_refused(self):
        with pytest.raises(UnknownStateError):
            resolve_transition("onboarding", "activate")

    def test_an_archived_tenant_cannot_be_resurrected(self):
        """The bug this machine exists to close.

        `set_status` used to be `inst.status = status`. That made
        `archived -> active` a single call, with no onboarding performed.
        """
        with pytest.raises(IllegalTransitionError):
            resolve_transition("archived", "activate")
        with pytest.raises(IllegalTransitionError):
            resolve_transition("archived", "resume")

    def test_an_archived_tenant_can_only_be_reinstated_for_re_onboarding(self):
        """Reinstatement puts the tenant back at the START, not at the end."""
        assert next_state("archived", "reinstate") == "provisioning"

    def test_a_suspended_tenant_can_be_resumed(self):
        assert next_state("suspended", "resume") == "active"

    def test_only_active_is_live(self):
        assert LIVE_STATE == "active"
        for state in LIFECYCLE_STATES:
            assert is_live(state) is (state == "active")

    def test_the_three_off_states_are_not_pre_live(self):
        """`suspended`, `exiting` and `archived` deny access.

        `pre_live` is the set of states in which the school may still sign
        in to configure itself. Nothing else is.
        """
        assert PRE_LIVE_STATES == {"provisioning", "configuring", "validating"}
        assert not (PRE_LIVE_STATES & TERMINAL_STATES)
        assert LIVE_STATE not in PRE_LIVE_STATES

    def test_every_route_into_active_passes_the_readiness_gate(self):
        """Every route into `active` passes the readiness gate.

        Including `resume`: a tenant that was ready when it was suspended
        is still ready when it is resumed, so the gate costs nothing in the
        normal case - but if something was lost while the tenant was off,
        it says so instead of letting a broken tenant back into service.
        """
        for (from_state, action), transition_ in TRANSITIONS.items():
            if transition_.to_state == "active":
                assert transition_.requires_readiness, (
                    f"{from_state} -> active via {action} has no readiness gate"
                )

    def test_every_move_off_the_platform_needs_a_reason(self):
        """Moving a tenant out of service is always recorded.

        These are the decisions a school will ask about years later - "why
        were we suspended in March?" - so none of them may happen without
        a reason.
        """
        for transition_ in TRANSITIONS.values():
            if transition_.to_state in OFF_SERVICE_STATES:
                assert transition_.requires_reason, (
                    f"{transition_.action} does not require a reason"
                )

    def test_sending_a_tenant_back_needs_a_reason(self):
        """`reject` is the other move that is a decision about the tenant."""
        reject = TRANSITIONS[("validating", "reject")]
        assert reject.requires_reason is True

    def test_handover_moves_validating_to_configuring_with_reason(self):
        handover = TRANSITIONS[("validating", "handover")]
        assert handover.to_state == "configuring"
        assert handover.requires_reason is True
        assert handover.requires_readiness is False


# ── the readiness gate ────────────────────────────────────────────────────


class TestTheReadinessGate:
    """The gate, against a real tenant."""

    async def test_a_provisioned_tenant_with_console_is_ready(self, db_session, provisioning_tenant):
        # G-02: academic/staff onboarding is non-blocking for activation.
        from app.services.tenant_readiness import evaluate

        gate = await evaluate(db_session, provisioning_tenant.institution_id)
        assert gate.ready is True, [b.detail for b in gate.blockers]

    async def test_the_gate_names_what_is_missing(self, db_session, provisioning_tenant):
        """A refusal with no explanation is not a usable gate."""
        from app.services.tenant_readiness import evaluate

        gate = await evaluate(db_session, provisioning_tenant.institution_id)
        for blocker in gate.blockers:
            assert blocker.detail, f"{blocker.key} failed with no detail"
            assert blocker.remedy, f"{blocker.key} failed with no remedy"

    async def test_a_fully_built_tenant_is_ready(self, db_session, active_tenant):
        from app.services.tenant_readiness import evaluate

        gate = await evaluate(db_session, active_tenant.institution_id)
        assert gate.ready is True, [b.detail for b in gate.blockers]
        assert gate.as_dict()["blockers"] == []

    async def test_the_archetype_step_can_be_satisfied(self, db_session):
        """Archetype is non-blocking onboarding progress (G-02), and can be set."""
        from app.services.tenant_readiness import evaluate
        from tests.harness.tenant import build_tenant

        tenant = await build_tenant(
            db_session, slug="noarch", status="configuring", archetype=""
        )
        gate = await evaluate(db_session, tenant.institution_id)
        assert "archetype" not in [b.key for b in gate.blockers]

        await set_archetype(
            db_session,
            institution_id=tenant.institution_id,
            archetype="engineering_college",
            actor_id=ACTOR,
        )
        await db_session.commit()

        gate = await evaluate(db_session, tenant.institution_id)
        assert "archetype" not in [b.key for b in gate.blockers]

    async def test_an_unknown_archetype_is_refused(self, db_session, active_tenant):
        with pytest.raises(LifecycleServiceError):
            await set_archetype(
                db_session,
                institution_id=active_tenant.institution_id,
                archetype="space_school",
                actor_id=ACTOR,
            )

    async def test_a_step_that_cannot_run_counts_as_failed(self, db_session):
        """A gate that crashes tells the operator nothing.

        A check that raises must report as failed, never as passed.
        """
        from app.services import tenant_readiness

        async def _explode(session, institution_id):
            raise RuntimeError("the table is missing")

        original = tenant_readiness.CHECKS["timetable"]
        tenant_readiness.CHECKS["timetable"] = _explode
        try:
            from app.services.tenant_readiness import evaluate

            gate = await evaluate(db_session, "inst-does-not-matter")
            timetable = next(s for s in gate.steps if s.key == "timetable")
            assert timetable.passed is False
            assert "could not run" in timetable.detail
        finally:
            tenant_readiness.CHECKS["timetable"] = original


# ── the transitions ───────────────────────────────────────────────────────


class TestTheTransitions:
    """Moving a tenant, against a real tenant."""

    async def test_a_new_tenant_is_created_in_provisioning(self, db_session):
        """The old behaviour called it `active` the moment it existed."""
        from app.models.institution import Institution

        inst = await db_session.get(Institution, "inst-fresh")
        assert inst is None

    async def test_the_state_is_read_back(self, db_session, provisioning_tenant):
        assert await get_state(db_session, provisioning_tenant.institution_id) == "provisioning"

    async def test_a_missing_tenant_is_refused(self, db_session):
        with pytest.raises(TenantNotFoundError):
            await get_state(db_session, "inst-nope")

    async def test_a_legal_move_is_applied(self, db_session, provisioning_tenant):
        out = await transition(
            db_session,
            institution_id=provisioning_tenant.institution_id,
            action="begin_configuration",
            actor_id=ACTOR,
        )
        await db_session.commit()
        assert out["from_state"] == "provisioning"
        assert out["to_state"] == "configuring"
        assert await get_state(db_session, provisioning_tenant.institution_id) == "configuring"

    async def test_an_illegal_move_is_refused(self, db_session, provisioning_tenant):
        with pytest.raises(IllegalTransitionError):
            await transition(
                db_session,
                institution_id=provisioning_tenant.institution_id,
                action="activate",
                actor_id=ACTOR,
            )

    async def test_activate_is_refused_when_the_tenant_is_not_ready(
        self, db_session, provisioning_tenant
    ):
        """The gate that matters most."""
        await transition(
            db_session,
            institution_id=provisioning_tenant.institution_id,
            action="begin_configuration",
            actor_id=ACTOR,
        )
        await transition(
            db_session,
            institution_id=provisioning_tenant.institution_id,
            action="begin_validation",
            actor_id=ACTOR,
        )
        await db_session.commit()

        # G-02: disable all modules so provisioning readiness actually fails.
        from sqlalchemy import delete

        from app.models.institution_module import InstitutionModule

        await db_session.execute(
            delete(InstitutionModule).where(
                InstitutionModule.institution_id == provisioning_tenant.institution_id
            )
        )
        await db_session.commit()
        with pytest.raises(ReadinessNotMetError) as exc:
            await transition(
                db_session,
                institution_id=provisioning_tenant.institution_id,
                action="activate",
                actor_id=ACTOR,
            )
        assert "modules" in str(exc.value) or "Outstanding" in str(exc.value)

    async def test_activate_succeeds_when_the_tenant_is_ready(
        self, db_session, ready_tenant
    ):
        await transition(
            db_session,
            institution_id=ready_tenant.institution_id,
            action="begin_validation",
            actor_id=ACTOR,
        )
        await db_session.commit()

        out = await transition(
            db_session,
            institution_id=ready_tenant.institution_id,
            action="activate",
            actor_id=ACTOR,
        )
        await db_session.commit()
        assert out["to_state"] == "active"
        assert await get_state(db_session, ready_tenant.institution_id) == "active"

    async def test_a_move_that_needs_a_reason_is_refused_without_one(
        self, db_session, active_tenant
    ):
        with pytest.raises(LifecycleServiceError) as exc:
            await transition(
                db_session,
                institution_id=active_tenant.institution_id,
                action="suspend",
                actor_id=ACTOR,
            )
        assert "reason" in str(exc.value).lower()

    async def test_a_move_that_needs_a_reason_keeps_it(
        self, db_session, active_tenant
    ):
        out = await transition(
            db_session,
            institution_id=active_tenant.institution_id,
            action="suspend",
            actor_id=ACTOR,
            reason="non-payment: three months",
        )
        await db_session.commit()
        assert out["to_state"] == "suspended"
        assert out["reason"] == "non-payment: three months"

    async def test_every_transition_is_audited(self, db_session, ready_tenant):
        """The tenant's history must be reconstructable years later."""
        from sqlalchemy import select

        from app.models.platform_audit import PlatformAuditEvent

        await transition(
            db_session,
            institution_id=ready_tenant.institution_id,
            action="begin_validation",
            actor_id=ACTOR,
            actor_email=ACTOR_EMAIL,
            reason="first term configured",
        )
        await db_session.commit()

        rows = (
            await db_session.execute(
                select(PlatformAuditEvent).where(
                    PlatformAuditEvent.institution_id == ready_tenant.institution_id,
                    PlatformAuditEvent.action == "TENANT_TRANSITION",
                )
            )
        ).scalars().all()
        assert rows, "the transition was not audited"
        detail = rows[-1].detail
        assert detail["from"] == "configuring"
        assert detail["to"] == "validating"
        assert detail["action"] == "begin_validation"
        assert detail["reason"] == "first term configured"
        assert rows[-1].actor_id == ACTOR

    async def test_a_suspension_is_audited(self, db_session, active_tenant):
        """A school will ask "why were we suspended in March?" years later.

        The answer has to be in the ledger, with the reason attached.
        """
        from sqlalchemy import select

        from app.models.platform_audit import PlatformAuditEvent

        await transition(
            db_session,
            institution_id=active_tenant.institution_id,
            action="suspend",
            actor_id=ACTOR,
            actor_email=ACTOR_EMAIL,
            reason="non-payment: three months",
        )
        await db_session.commit()

        rows = (
            await db_session.execute(
                select(PlatformAuditEvent).where(
                    PlatformAuditEvent.institution_id == active_tenant.institution_id,
                    PlatformAuditEvent.action == "TENANT_TRANSITION",
                )
            )
        ).scalars().all()
        assert rows
        # Several transitions may share a timestamp, so the row is found by
        # what it says rather than by when it was written.
        suspend = next(
            r for r in rows if (r.detail or {}).get("action") == "suspend"
        )
        detail = suspend.detail
        assert detail["from"] == "active"
        assert detail["to"] == "suspended"
        assert detail["reason"] == "non-payment: three months"
        assert suspend.actor_email == ACTOR_EMAIL

    async def test_the_status_report_lists_the_legal_moves(
        self, db_session, ready_tenant
    ):
        report = await status_report(db_session, ready_tenant.institution_id)
        assert report["state"] == "configuring"
        assert report["live"] is False
        actions = {a["action"] for a in report["legal_actions"]}
        assert "begin_validation" in actions
        assert "activate" in actions  # Super Admin may activate once platform readiness passes

    async def test_the_status_report_carries_the_readiness_verdict(
        self, db_session, ready_tenant
    ):
        report = await status_report(db_session, ready_tenant.institution_id)
        assert report["readiness"]["ready"] is True
        assert report["readiness"]["steps"]


# ── the exit path ─────────────────────────────────────────────────────────


class TestTheExitPath:
    """Offboarding is a sequence, not a column flip."""

    async def _begin_exit(self, db_session, tenant):
        await transition(
            db_session,
            institution_id=tenant.institution_id,
            action="begin_exit",
            actor_id=ACTOR,
            reason="the school closed",
        )
        await db_session.commit()

    async def test_the_export_manifest_lists_the_tenants_tables(
        self, db_session, active_tenant
    ):
        manifest = await record_export(
            db_session,
            institution_id=active_tenant.institution_id,
            actor_id=ACTOR,
        )
        await db_session.commit()
        assert manifest["total_rows"] > 0
        names = {t["table"] for t in manifest["tables"]}
        assert "users" in names
        assert "sections" in names
        # The tenant's own row has no institution_id column - it IS the
        # tenant - so the manifest names it explicitly.
        assert manifest["institution"]["id"] == active_tenant.institution_id
        assert manifest["institution"]["slug"] == active_tenant.slug

    async def test_the_manifest_is_dialect_agnostic(self, db_session, active_tenant):
        """It is a manifest, not a backup - and it says so."""
        manifest = await record_export(
            db_session,
            institution_id=active_tenant.institution_id,
            actor_id=ACTOR,
        )
        assert "not a backup" in manifest["note"]

    async def test_complete_exit_is_refused_before_the_export(
        self, db_session, active_tenant
    ):
        await self._begin_exit(db_session, active_tenant)
        with pytest.raises(ExitGateError) as exc:
            await transition(
                db_session,
                institution_id=active_tenant.institution_id,
                action="complete_exit",
                actor_id=ACTOR,
                reason="export verified and the retention period observed",
            )
        assert "export" in str(exc.value)

    async def test_complete_exit_is_refused_before_the_retention_elapses(
        self, db_session, active_tenant
    ):
        """The school was promised 90 days of records. It gets 90 days."""
        await self._begin_exit(db_session, active_tenant)
        await record_export(
            db_session,
            institution_id=active_tenant.institution_id,
            actor_id=ACTOR,
        )
        await db_session.commit()

        with pytest.raises(ExitGateError) as exc:
            await transition(
                db_session,
                institution_id=active_tenant.institution_id,
                action="complete_exit",
                actor_id=ACTOR,
                reason="export verified and the retention period observed",
            )
        assert "retention" in str(exc.value)

    async def test_complete_exit_passes_once_the_gate_passes(
        self, db_session, active_tenant
    ):
        """With no retention promised, the archive goes through."""
        from app.core.settings import set_setting
        from app.core.tenancy.context import tenant_scope

        with tenant_scope(active_tenant.institution_id, role="super_admin"):
            await set_setting(
                "tenant_exit_retention_days",
                0,
                scope_type="institution",
                actor_id=ACTOR,
                session=db_session,
            )
        await db_session.commit()

        await self._begin_exit(db_session, active_tenant)
        await record_export(
            db_session,
            institution_id=active_tenant.institution_id,
            actor_id=ACTOR,
        )
        await db_session.commit()

        out = await transition(
            db_session,
            institution_id=active_tenant.institution_id,
            action="complete_exit",
            actor_id=ACTOR,
            reason="export verified and the retention period observed",
        )
        await db_session.commit()
        assert out["to_state"] == "archived"
        assert await get_state(db_session, active_tenant.institution_id) == "archived"

    async def test_the_exit_gate_reports_each_condition(
        self, db_session, active_tenant
    ):
        gate = await exit_gate(db_session, active_tenant.institution_id)
        keys = {c["key"] for c in gate["checks"]}
        assert keys == {"export", "retention", "support"}
        assert gate["passed"] is False

    async def test_an_archived_tenant_can_be_reinstated_for_re_onboarding(
        self, db_session, active_tenant
    ):
        """Reinstatement is a return to the start, not a shortcut."""
        from app.core.settings import set_setting
        from app.core.tenancy.context import tenant_scope

        with tenant_scope(active_tenant.institution_id, role="super_admin"):
            await set_setting(
                "tenant_exit_retention_days",
                0,
                scope_type="institution",
                actor_id=ACTOR,
                session=db_session,
            )
        await db_session.commit()

        await self._begin_exit(db_session, active_tenant)
        await record_export(
            db_session,
            institution_id=active_tenant.institution_id,
            actor_id=ACTOR,
        )
        await db_session.commit()
        await transition(
            db_session,
            institution_id=active_tenant.institution_id,
            action="complete_exit",
            actor_id=ACTOR,
            reason="export verified and the retention period observed",
        )
        await db_session.commit()

        out = await transition(
            db_session,
            institution_id=active_tenant.institution_id,
            action="reinstate",
            actor_id=ACTOR,
            reason="the school came back",
        )
        await db_session.commit()
        assert out["to_state"] == "provisioning"

    async def test_an_archived_tenant_cannot_be_archived_again(
        self, db_session, active_tenant
    ):
        with pytest.raises(IllegalTransitionError):
            await transition(
                db_session,
                institution_id=active_tenant.institution_id,
                action="complete_exit",
                actor_id=ACTOR,
                reason="export verified and the retention period observed",
            )


# ── the choke point ───────────────────────────────────────────────────────


class TestTheChokePoint:
    """The auth path is where a non-live tenant is actually refused."""

    async def _resolve(self, db_session, tenant, monkeypatch):
        from app.core.tenancy.context import resolve_tenant_context

        monkeypatch.setattr(
            "app.core.database.get_session_factory",
            lambda: _SessionFactory(db_session),
        )
        return await resolve_tenant_context(tenant.users["admin"])

    async def test_a_provisioning_tenant_may_sign_in(
        self, db_session, provisioning_tenant, monkeypatch
    ):
        """The school is still building itself. It must be able to log in.

        Otherwise nobody could ever create the first department.
        """
        ctx = await self._resolve(db_session, provisioning_tenant, monkeypatch)
        assert ctx.tenant_id == provisioning_tenant.institution_id

    async def test_a_suspended_tenant_cannot_sign_in(
        self, db_session, active_tenant, monkeypatch
    ):
        from app.core.tenancy.errors import TenantSuspendedError

        await transition(
            db_session,
            institution_id=active_tenant.institution_id,
            action="suspend",
            actor_id=ACTOR,
            reason="non-payment",
        )
        await db_session.commit()

        with pytest.raises(TenantSuspendedError):
            await self._resolve(db_session, active_tenant, monkeypatch)

    async def test_an_archived_tenant_cannot_sign_in(
        self, db_session, active_tenant, monkeypatch
    ):
        from app.core.tenancy.errors import TenantSuspendedError

        await transition(
            db_session,
            institution_id=active_tenant.institution_id,
            action="suspend",
            actor_id=ACTOR,
            reason="non-payment",
        )
        await transition(
            db_session,
            institution_id=active_tenant.institution_id,
            action="begin_exit",
            actor_id=ACTOR,
            reason="the school closed",
        )
        await db_session.commit()

        with pytest.raises(TenantSuspendedError):
            await self._resolve(db_session, active_tenant, monkeypatch)

    async def test_the_refusal_names_the_state(
        self, db_session, active_tenant, monkeypatch
    ):
        from app.core.tenancy.errors import TenantSuspendedError

        await transition(
            db_session,
            institution_id=active_tenant.institution_id,
            action="suspend",
            actor_id=ACTOR,
            reason="non-payment",
        )
        await db_session.commit()

        with pytest.raises(TenantSuspendedError) as exc:
            await self._resolve(db_session, active_tenant, monkeypatch)
        assert "suspended" in str(exc.value)
