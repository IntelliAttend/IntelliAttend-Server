"""WorkflowEngine - one approval mechanism for the whole platform.

The student lifecycle needs an approval at almost every stage (admission
approval, fee refund approval, promotion approval, transfer-certificate
approval) and the money lifecycle needs several more. Each of those used to
be a bespoke set of endpoints. Now each is a seeded workflow definition and
the engine enforces the rules.

Guarantees
----------
* **Legal moves only.** An action is applied only if a transition declares
  ``(from_state, action)``. Anything else is a 409, never a silent no-op.
* **Capability gates.** A transition may demand a capability; the engine
  checks the acting user's capabilities, not a role name.
* **Audit complete.** Every transition appends to ``history`` with actor,
  action, from/to state, comment and time.
* **Tenant safe.** Instances are read through ``scope_select`` and stamped
  through ``stamp_instance`` - a missing tenant context fails closed.
* **Terminal states are final.** A state marked terminal accepts no action.

Usage
-----
    inst = await WorkflowEngine.start(
        workflow_code="admission.approval",
        entity_type="admission",
        entity_id=admission.id,
        payload={"student_name": ...},
        created_by=ctx.user_id,
    )
    await WorkflowEngine.act(
        instance_id=inst["id"], action="approve",
        actor_id=ctx.user_id, actor_capabilities=ctx.permissions,
    )
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select, stamp_instance
from app.core.time import now, to_utc
from app.models.workflow import WorkflowDefinition, WorkflowInstance, WorkflowTransition

logger = logging.getLogger(__name__)


class WorkflowError(Exception):
    """Base class for workflow failures."""


class WorkflowNotFoundError(WorkflowError):
    """No definition, transition or instance matched."""


class IllegalTransitionError(WorkflowError):
    """The requested action is not legal from the current state."""


class CapabilityDeniedError(WorkflowError):
    """The actor lacks the capability the transition requires."""


class WorkflowEngine:
    """Stateless helpers over the workflow tables."""

    # ------------------------------------------------------------------
    # reads
    # ------------------------------------------------------------------
    @staticmethod
    async def _definition(
        session: AsyncSession, workflow_code: str
    ) -> WorkflowDefinition | None:
        stmt = scope_select(select(WorkflowDefinition), WorkflowDefinition).where(
            WorkflowDefinition.id == workflow_code,
            WorkflowDefinition.is_active.is_(True),
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    @staticmethod
    async def transitions_for(
        session: AsyncSession, workflow_code: str, from_state: str | None = None
    ) -> list[WorkflowTransition]:
        stmt = scope_select(select(WorkflowTransition), WorkflowTransition).where(
            WorkflowTransition.workflow_code == workflow_code
        )
        if from_state is not None:
            stmt = stmt.where(WorkflowTransition.from_state == from_state)
        stmt = stmt.order_by(WorkflowTransition.order)
        return list((await session.execute(stmt)).scalars().all())

    @staticmethod
    async def get_instance(
        session: AsyncSession, instance_id: str
    ) -> WorkflowInstance | None:
        stmt = scope_select(
            select(WorkflowInstance).where(WorkflowInstance.id == instance_id),
            WorkflowInstance,
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    @staticmethod
    async def list_for_entity(
        session: AsyncSession, entity_type: str, entity_id: str
    ) -> list[WorkflowInstance]:
        stmt = scope_select(
            select(WorkflowInstance)
            .where(
                WorkflowInstance.entity_type == entity_type,
                WorkflowInstance.entity_id == entity_id,
            )
            .order_by(WorkflowInstance.created_at.desc()),
            WorkflowInstance,
        )
        return list((await session.execute(stmt)).scalars().all())

    @staticmethod
    async def available_actions(
        session: AsyncSession, instance: WorkflowInstance, actor_capabilities: list[str] | None
    ) -> list[dict[str, Any]]:
        """Actions the actor may take right now, with labels and gates."""
        caps = set(actor_capabilities or [])
        out: list[dict[str, Any]] = []
        for tr in await WorkflowEngine.transitions_for(
            session, instance.workflow_code, instance.state
        ):
            allowed = tr.required_capability is None or tr.required_capability in caps
            out.append(
                {
                    "action": tr.action,
                    "label": tr.label or tr.action,
                    "to_state": tr.to_state,
                    "required_capability": tr.required_capability,
                    "allowed": allowed,
                    "requires_comment": tr.requires_comment,
                    "is_terminal": tr.is_terminal,
                }
            )
        return out

    # ------------------------------------------------------------------
    # writes
    # ------------------------------------------------------------------
    @staticmethod
    async def start(
        *,
        workflow_code: str,
        entity_type: str,
        entity_id: str,
        payload: dict[str, Any] | None = None,
        context: dict[str, Any] | None = None,
        created_by: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Start a workflow instance in its definition's initial state.

        Pass ``session`` to join an existing transaction (the caller's own
        write and the instance commit together).
        """
        if session is not None:
            return await WorkflowEngine._start_in(
                session,
                workflow_code=workflow_code,
                entity_type=entity_type,
                entity_id=entity_id,
                payload=payload,
                context=context,
                created_by=created_by,
            )

        factory = get_session_factory()
        async with factory() as own:
            result = await WorkflowEngine._start_in(
                own,
                workflow_code=workflow_code,
                entity_type=entity_type,
                entity_id=entity_id,
                payload=payload,
                context=context,
                created_by=created_by,
            )
            await own.commit()
            return result

    @staticmethod
    async def _start_in(
        session: AsyncSession,
        *,
        workflow_code: str,
        entity_type: str,
        entity_id: str,
        payload: dict[str, Any] | None,
        context: dict[str, Any] | None,
        created_by: str | None,
    ) -> dict[str, Any]:
        definition = await WorkflowEngine._definition(session, workflow_code)
        if definition is None:
            raise WorkflowNotFoundError(f"Unknown workflow {workflow_code!r}")

        existing = (
            await session.execute(
                scope_select(
                    select(WorkflowInstance).where(
                        WorkflowInstance.workflow_code == workflow_code,
                        WorkflowInstance.entity_type == entity_type,
                        WorkflowInstance.entity_id == entity_id,
                    ),
                    WorkflowInstance,
                )
            )
        ).scalars().first()
        if existing is not None:
            raise WorkflowError(
                f"{entity_type} {entity_id!r} already has workflow instance {existing.id} "
                f"in state {existing.state!r}"
            )

        instance = WorkflowInstance(
            workflow_code=workflow_code,
            entity_type=entity_type,
            entity_id=entity_id,
            state=definition.initial_state,
            payload=payload or {},
            context=context or {},
            history=[],
            created_by=created_by,
            state_entered_at=to_utc(now()),
        )
        stamp_instance(instance)
        session.add(instance)
        await session.flush()

        await session.refresh(instance)
        return {
            "id": instance.id,
            "workflow_code": instance.workflow_code,
            "entity_type": instance.entity_type,
            "entity_id": instance.entity_id,
            "state": instance.state,
            "created_at": instance.created_at,
        }

    @staticmethod
    async def act(
        *,
        instance_id: str,
        action: str,
        actor_id: str | None,
        actor_capabilities: list[str] | None = None,
        comment: str | None = None,
        context_patch: dict[str, Any] | None = None,
        session: AsyncSession | None = None,
        allow_admission_enrol: bool = False,
        fee_structure_id: str | None = None,
    ) -> dict[str, Any]:
        """Apply an action to an instance.

        Raises IllegalTransitionError when the move is not declared, and
        CapabilityDeniedError when the actor lacks the required capability.
        """
        if session is not None:
            return await WorkflowEngine._act_in(
                session,
                instance_id=instance_id,
                action=action,
                actor_id=actor_id,
                actor_capabilities=actor_capabilities,
                comment=comment,
                context_patch=context_patch,
                allow_admission_enrol=allow_admission_enrol,
                fee_structure_id=fee_structure_id,
            )

        factory = get_session_factory()
        async with factory() as own:
            result = await WorkflowEngine._act_in(
                own,
                instance_id=instance_id,
                action=action,
                actor_id=actor_id,
                actor_capabilities=actor_capabilities,
                comment=comment,
                context_patch=context_patch,
                allow_admission_enrol=allow_admission_enrol,
                fee_structure_id=fee_structure_id,
            )
            await own.commit()
            return result

    @staticmethod
    async def _act_in(
        session: AsyncSession,
        *,
        instance_id: str,
        action: str,
        actor_id: str | None,
        actor_capabilities: list[str] | None,
        comment: str | None,
        context_patch: dict[str, Any] | None,
        allow_admission_enrol: bool = False,
        fee_structure_id: str | None = None,
    ) -> dict[str, Any]:
        instance = await WorkflowEngine.get_instance(session, instance_id)
        if instance is None:
            raise WorkflowNotFoundError(f"No workflow instance {instance_id!r}")

        # The admission enrol transition creates a User, StudentProfile and
        # Enrollment and emits the outbox event. The generic workflow endpoint
        # only knows how to flip state; it must never be allowed to perform
        # that handoff (it would leave a "ghost student" with no records).
        if (
            instance.workflow_code == "admission.approval"
            and action == "enrol"
            and not allow_admission_enrol
        ):
            raise IllegalTransitionError(
                "Enrol an admission through POST /api/v1/admissions/{id}/enrol; "
                "the generic workflow act route cannot create the student handoff"
            )

        transition = None
        for tr in await WorkflowEngine.transitions_for(
            session, instance.workflow_code, instance.state
        ):
            if tr.action == action:
                transition = tr
                break
        if transition is None:
            raise IllegalTransitionError(
                f"Action {action!r} is not legal from state {instance.state!r} "
                f"of {instance.workflow_code!r}"
            )

        if transition.required_capability:
            caps = set(actor_capabilities or [])
            if transition.required_capability not in caps:
                raise CapabilityDeniedError(
                    f"Capability {transition.required_capability!r} is required for "
                    f"{action!r} on {instance.workflow_code!r}"
                )
        if transition.requires_comment and not (comment or "").strip():
            raise WorkflowError(f"Action {action!r} requires a comment")

        # Admission approval OTP gate: the generic workflow route must not
        # bypass the guardian-phone verification the admissions service
        # enforces. The check is a no-op unless the institution requires it.
        if instance.workflow_code == "admission.approval" and action == "approve":
            from app.models.admission import Admission
            from app.services.guardian_otp import (
                GuardianOtpRequiredError,
                GuardianOtpService,
            )

            admission = (
                await session.execute(
                    scope_select(
                        select(Admission).where(Admission.id == instance.entity_id), Admission
                    )
                )
            ).scalar_one_or_none()
            if admission is None:
                raise WorkflowNotFoundError(
                    f"No admission {instance.entity_id!r} for this workflow instance"
                )
            try:
                await GuardianOtpService.assert_guardian_verified_for_approval(
                    session, admission
                )
            except GuardianOtpRequiredError as exc:
                raise IllegalTransitionError(str(exc)) from exc

        stamp = to_utc(now())
        from_state = instance.state
        instance.state = transition.to_state
        instance.state_entered_at = stamp
        instance.context = {**(instance.context or {}), **(context_patch or {})}
        history = list(instance.history or [])
        history.append(
            {
                "action": action,
                "from_state": from_state,
                "to_state": transition.to_state,
                "actor_id": actor_id,
                "at": stamp.isoformat(),
                "comment": comment,
            }
        )
        instance.history = history

        if transition.is_terminal:
            instance.closed_at = stamp
            instance.decided_by = actor_id
            instance.decided_at = stamp
            instance.due_at = None
        else:
            instance.due_at = (
                stamp + timedelta(hours=transition.sla_hours)
                if transition.sla_hours
                else None
            )

        await session.flush()

        # The inline admission endpoint refuses agree_fee without a fee
        # structure. The generic inbox must apply the same rule, otherwise it
        # can move an admission to fee_selected with no agreement to enrol.
        if (
            instance.workflow_code == "admission.approval"
            and instance.entity_type == "admission"
            and action == "agree_fee"
            and not fee_structure_id
        ):
            raise WorkflowError("agree_fee requires fee_structure_id")

        # Keep the admission state mirror consistent when an approval is
        # applied through the generic workflow API. Enrol is excluded: it
        # creates User/StudentProfile/Enrollment and must go through
        # AdmissionService.enrol, which updates the mirror itself.
        if (
            instance.workflow_code == "admission.approval"
            and instance.entity_type == "admission"
            and transition.to_state != "student"
        ):
            from app.models.admission import Admission

            admission = (
                await session.execute(
                    scope_select(
                        select(Admission).where(Admission.id == instance.entity_id),
                        Admission,
                    )
                )
            ).scalar_one_or_none()
            if admission is not None:
                admission.state = transition.to_state
                # Parity with AdmissionService._act_in: an approval in the
                # generic inbox must carry the same actor metadata, and fee
                # selection must remember which structure was agreed.
                if action == "approve" and transition.to_state == "approved":
                    admission.approved_by = actor_id
                    admission.approved_at = stamp
                if action == "agree_fee" and fee_structure_id:
                    admission.fee_structure_id = fee_structure_id
                    admission.fee_selected_at = stamp
                await session.flush()

        # Keep fee refund mirror consistent when paid through generic workflow API.
        if instance.workflow_code == "fee.refund" and instance.entity_type == "fee_refund":
            from app.models.fee import FeeRefund

            refund = (
                await session.execute(
                    scope_select(select(FeeRefund).where(FeeRefund.id == instance.entity_id), FeeRefund)
                )
            ).scalar_one_or_none()
            if refund is not None:
                refund.status = transition.to_state
                if transition.to_state == "paid":
                    refund.paid_at = stamp
                    refund.paid_by = actor_id
                await session.flush()

        logger.info(
            "workflow transition applied: code=%s instance=%s %s->%s actor=%s",
            instance.workflow_code,
            instance.id,
            from_state,
            transition.to_state,
            actor_id,
        )
        return {
            "id": instance.id,
            "state": instance.state,
            "from_state": from_state,
            "to_state": transition.to_state,
            "action": action,
            "due_at": instance.due_at,
            "closed": instance.closed_at is not None,
        }


__all__ = [
    "CapabilityDeniedError",
    "IllegalTransitionError",
    "WorkflowEngine",
    "WorkflowError",
    "WorkflowNotFoundError",
]
