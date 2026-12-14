"""IdentityCardEngine — one order-to-issue pipeline for every person type.

All entry points (admission, manual, bulk, onboarding, reissue) call this class.
It validates config, resolves the subject on the server, snapshots the printed
data and never writes a chip UID — plastic is handled by the RFID registry.
"""

from __future__ import annotations
from app.core.tenancy.repository import guard_fetch_or_none, scope_select

import secrets
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import now
from app.models.id_card import IdCardDomain, IdCardOrder, IdCardTemplate
from app.models.rfid import RfidCardEvent
from app.modules.id_cards.config import IdCardConfig
from app.modules.id_cards.errors import (
    AudienceNotAllowedError,
    CardNotFoundError,
    CardStateError,
    CrossTenantError,
    OrderNotFoundError,
    TemplateDisabledError,
    TemplateNotFoundError,
)
from app.modules.id_cards.resolvers import resolve_subject
from app.modules.id_cards.schemas import BulkIssueRequest, OrderCreate, TemplateCreate


# Canonical order lifecycle (matches the admin panel workflow).
ORDER_PENDING = "PENDING"
ORDER_APPROVED = "APPROVED"
ORDER_GENERATED = "GENERATED"
ORDER_ISSUED = "ISSUED"
ORDER_CANCELLED = "CANCELLED"
LEGACY_ORDER_STATE = {"ORDERED": ORDER_PENDING, "PRODUCED": ORDER_GENERATED}

LIVE_CARD_STATUSES = frozenset({"GENERATED", "ISSUED", "ACTIVE"})
DEAD_CARD_STATUSES = frozenset({"REPLACED", "REVOKED", "BLOCKED", "RETIRED"})


class IdentityCardEngine:
    """Core engine for templates, orders and logical cards."""

    @staticmethod
    def _order_state(order: IdCardOrder) -> str:
        """Read legacy rows with their modern equivalent."""
        return LEGACY_ORDER_STATE.get(order.status, order.status)

    @staticmethod
    async def _event(
        session: AsyncSession,
        institution_id: str,
        action: str,
        *,
        order: IdCardOrder | None = None,
        card: IdCardDomain | None = None,
        actor: str | None = None,
        reason: str | None = None,
    ) -> None:
        session.add(
            RfidCardEvent(
                institution_id=institution_id,
                action=action,
                card_id=card.id if card is not None else None,
                person_id=(card or order).person_id if (card or order) is not None else None,
                actor=actor,
                reason=reason,
                before_state=(order.status if order is not None else None),
                after_state=(card.status if card is not None else (order.status if order is not None else None)),
            )
        )

    @staticmethod
    async def _has_live_card(session: AsyncSession, institution_id: str, person_id: str) -> bool:
        count = (
            await session.execute(
                select(func.count())
                .select_from(IdCardDomain)
                .where(
                    IdCardDomain.institution_id == institution_id,
                    IdCardDomain.person_id == person_id,
                    IdCardDomain.status.notin_(DEAD_CARD_STATUSES),
                    IdCardDomain.deleted_at.is_(None),
                )
            )
        ).scalar()
        return bool(count)

    @staticmethod
    async def _has_live_order(session: AsyncSession, institution_id: str, person_id: str) -> bool:
        count = (
            await session.execute(
                select(func.count())
                .select_from(IdCardOrder)
                .where(
                    IdCardOrder.institution_id == institution_id,
                    IdCardOrder.person_id == person_id,
                    IdCardOrder.status.in_(
                        [ORDER_PENDING, ORDER_APPROVED, ORDER_GENERATED, ORDER_ISSUED,
                         "ORDERED", "PRODUCED"]
                    ),
                )
            )
        ).scalar()
        return bool(count)

    # ---------------------------------------------------------- templates
    @staticmethod
    async def create_template(
        session: AsyncSession,
        institution_id: str,
        payload: TemplateCreate,
        config: IdCardConfig,
    ) -> IdCardTemplate:
        audience = payload.audience.strip().lower()
        if audience not in config.enabled_audiences:
            raise AudienceNotAllowedError(audience, "config")
        previous = (
            await session.execute(
                select(func.max(IdCardTemplate.version)).where(
                    IdCardTemplate.institution_id == institution_id,
                    IdCardTemplate.code == payload.code,
                )
            )
        ).scalar()
        template = IdCardTemplate(
            institution_id=institution_id,
            code=payload.code,
            name=payload.name,
            audience=audience,
            preview_url=payload.preview_url,
            palette=payload.palette,
            field_layout=payload.field_layout,
            animation_preset=payload.animation_preset,
            design=payload.design,
            enabled=payload.enabled,
            version=int(previous or 0) + 1,
        )
        session.add(template)
        await session.flush()
        return template

    @staticmethod
    async def list_templates(
        session: AsyncSession,
        institution_id: str,
        *,
        audience: str | None = None,
        enabled_only: bool = True,
    ) -> list[IdCardTemplate]:
        stmt = select(IdCardTemplate).where(IdCardTemplate.institution_id == institution_id)
        if audience:
            stmt = stmt.where(IdCardTemplate.audience == audience.strip().lower())
        if enabled_only:
            stmt = stmt.where(IdCardTemplate.enabled.is_(True))
        return list((await session.execute(stmt.order_by(IdCardTemplate.code))).scalars().all())

    # ------------------------------------------------------------- orders
    @staticmethod
    async def _next_code(
        session: AsyncSession,
        institution_id: str,
        column: Any,
        model: Any,
        prefix: str,
    ) -> str:
        """Generate a tenant-unique, human-readable code with bounded retries."""
        for _ in range(10):
            candidate = f"{prefix}-{secrets.token_hex(3).upper()}"
            exists = (
                await session.execute(
                    select(func.count())
                    .select_from(model)
                    .where(
                        model.institution_id == institution_id,
                        column == candidate,
                    )
                )
            ).scalar()
            if not exists:
                return candidate
        raise RuntimeError("Could not allocate a unique card code")

    @staticmethod
    async def book_order(
        session: AsyncSession,
        institution_id: str,
        payload: OrderCreate,
        config: IdCardConfig,
    ) -> IdCardOrder:
        """Book a template for a person. The student 'dress order' step."""
        template = await guard_fetch_or_none(session.get(IdCardTemplate, payload.template_id))
        if template is None or str(template.institution_id) != str(institution_id):
            raise CrossTenantError() if template is not None else TemplateNotFoundError()
        if not template.enabled:
            raise TemplateDisabledError()
        if template.audience not in config.enabled_audiences:
            raise AudienceNotAllowedError(template.audience, payload.person_role)
        if await IdentityCardEngine._has_live_card(session, institution_id, payload.person_id):
            raise CardStateError("ACTIVE_CARD_EXISTS", "no live card")
        if await IdentityCardEngine._has_live_order(session, institution_id, payload.person_id):
            raise CardStateError("ACTIVE_ORDER_EXISTS", "no live order")

        order = IdCardOrder(
            institution_id=institution_id,
            template_id=template.id,
            person_id=payload.person_id,
            person_role=payload.person_role,
            customisation=payload.customisation,
            animation_id=payload.animation_id,
            id_code=await IdentityCardEngine._next_code(
                session, institution_id, IdCardOrder.id_code, IdCardOrder, config.id_code_prefix
            ),
            status=ORDER_PENDING,
            source=payload.source,
            created_by=payload.created_by,
        )
        session.add(order)
        await session.flush()
        return order

    @staticmethod
    async def _get_order(
        session: AsyncSession, institution_id: str, order_id: int
    ) -> IdCardOrder:
        order = await guard_fetch_or_none(session.get(IdCardOrder, order_id))
        if order is None:
            raise OrderNotFoundError()
        if str(order.institution_id) != str(institution_id):
            raise CrossTenantError()
        return order

    @staticmethod
    async def _get_card(session: AsyncSession, institution_id: str, card_id: int) -> IdCardDomain:
        card = await guard_fetch_or_none(session.get(IdCardDomain, card_id))
        if card is None:
            raise CardNotFoundError()
        if str(card.institution_id) != str(institution_id):
            raise CrossTenantError()
        return card

    # ----------------------------------------------------------- lifecycle
    @staticmethod
    async def approve(
        session: AsyncSession,
        institution_id: str,
        order_id: int,
        *,
        actor: str | None = None,
    ) -> IdCardOrder:
        """PENDING -> APPROVED. Rejects every other state, including repeats."""
        order = await IdentityCardEngine._get_order(session, institution_id, order_id)
        state = IdentityCardEngine._order_state(order)
        if state != ORDER_PENDING:
            raise CardStateError(order.status, "PENDING")
        order.status = ORDER_APPROVED
        await IdentityCardEngine._event(
            session, institution_id, "CARD_APPROVED", order=order, actor=actor
        )
        await session.flush()
        return order

    @staticmethod
    async def generate(
        session: AsyncSession,
        institution_id: str,
        order_id: int,
        *,
        config: IdCardConfig,
        actor: str | None = None,
        artifact_url: str | None = None,
    ) -> IdCardDomain:
        """APPROVED -> GENERATED. Creates the logical card without issuing it."""
        order = await IdentityCardEngine._get_order(session, institution_id, order_id)
        state = IdentityCardEngine._order_state(order)
        if state != ORDER_APPROVED:
            raise CardStateError(order.status, "APPROVED")
        existing = (
            await session.execute(
                select(IdCardDomain).where(
                    IdCardDomain.institution_id == institution_id,
                    IdCardDomain.order_id == order.id,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise CardStateError("ALREADY_GENERATED", "no existing card for this order")

        subject = await resolve_subject(
            session,
            institution_id=institution_id,
            person_id=order.person_id,
            role=order.person_role,
        )
        template = await guard_fetch_or_none(session.get(IdCardTemplate, order.template_id))
        if template is None or str(template.institution_id) != str(institution_id):
            raise CrossTenantError()
        if await IdentityCardEngine._has_live_card(session, institution_id, order.person_id):
            raise CardStateError("ACTIVE_CARD_EXISTS", "no live card")

        generated_at = now()
        card = IdCardDomain(
            institution_id=institution_id,
            order_id=order.id,
            person_id=order.person_id,
            person_role=order.person_role,
            card_number=order.id_code,
            status="GENERATED",
            version=1,
            valid_from=generated_at,
            valid_until=None,  # cards do not expire
            artifact_url=artifact_url,
            data_snapshot={
                "subject": subject,
                "template": {
                    "id": template.id,
                    "code": template.code,
                    "name": template.name,
                    "audience": template.audience,
                    "palette": template.palette,
                    "field_layout": template.field_layout,
                    "animation_preset": template.animation_preset,
                    # Immutable copy of the data-driven design (when present).
                    # Legacy themes leave this null and keep the old renderer.
                    "design": template.design,
                },
                "customisation": order.customisation or {},
                "animation_id": order.animation_id,
                "generated_at": generated_at.isoformat(),
            },
        )
        session.add(card)
        order.status = ORDER_GENERATED
        await IdentityCardEngine._event(
            session, institution_id, "CARD_GENERATED", order=order, card=card, actor=actor
        )
        await session.flush()
        return card

    @staticmethod
    async def issue_order(
        session: AsyncSession,
        institution_id: str,
        order_id: int,
        *,
        config: IdCardConfig,
        actor: str | None = None,
        artifact_url: str | None = None,
    ) -> IdCardDomain:
        """GENERATED -> ISSUED. Issues an already generated card exactly once."""
        order = await IdentityCardEngine._get_order(session, institution_id, order_id)
        state = IdentityCardEngine._order_state(order)
        if state != ORDER_GENERATED:
            raise CardStateError(order.status, "GENERATED")
        card = (
            await session.execute(
                select(IdCardDomain).where(
                    IdCardDomain.institution_id == institution_id,
                    IdCardDomain.order_id == order.id,
                )
            )
        ).scalar_one_or_none()
        if card is None:
            raise CardNotFoundError()
        if card.status != "GENERATED":
            raise CardStateError(card.status, "GENERATED")

        snapshot = dict(card.data_snapshot or {})
        snapshot["issued_at"] = now().isoformat()
        card.data_snapshot = snapshot
        card.status = "ISSUED"
        card.valid_until = None
        if artifact_url:
            card.artifact_url = artifact_url
        order.status = ORDER_ISSUED
        await IdentityCardEngine._event(
            session, institution_id, "CARD_ISSUED", order=order, card=card, actor=actor
        )
        await session.flush()
        return card

    @staticmethod
    async def issue_card(
        session: AsyncSession,
        institution_id: str,
        card_id: int,
        *,
        config: IdCardConfig,
        actor: str | None = None,
    ) -> IdCardDomain:
        card = await IdentityCardEngine._get_card(session, institution_id, card_id)
        return await IdentityCardEngine.issue_order(
            session, institution_id, card.order_id, config=config, actor=actor
        )

    @staticmethod
    async def issue(
        session: AsyncSession,
        institution_id: str,
        order_id: int,
        *,
        config: IdCardConfig,
        actor: str | None = None,
        artifact_url: str | None = None,
    ) -> IdCardDomain:
        """Compatibility helper for internal callers (bulk/reissue).

        Runs only the remaining valid transitions in one transaction. External
        clients should use approve -> generate -> issue explicitly.
        """
        order = await IdentityCardEngine._get_order(session, institution_id, order_id)
        state = IdentityCardEngine._order_state(order)
        if order.status == "PRODUCED":
            order.status = ORDER_APPROVED
            await session.flush()
            state = ORDER_APPROVED
        if state == ORDER_PENDING:
            await IdentityCardEngine.approve(session, institution_id, order_id, actor=actor)
        if IdentityCardEngine._order_state(order) == ORDER_APPROVED:
            await IdentityCardEngine.generate(
                session, institution_id, order_id, config=config, actor=actor,
                artifact_url=artifact_url,
            )
        return await IdentityCardEngine.issue_order(
            session, institution_id, order_id, config=config, actor=actor,
            artifact_url=artifact_url,
        )

    @staticmethod
    async def activate(session: AsyncSession, card: IdCardDomain) -> IdCardDomain:
        """Called by the RFID registry once a chip UID is bound."""
        if card.status not in {"ISSUED", "ACTIVE"}:
            raise CardStateError(card.status, "ISSUED or ACTIVE")
        card.status = "ACTIVE"
        await session.flush()
        return card

    @staticmethod
    async def reissue(
        session: AsyncSession,
        institution_id: str,
        card_id: int,
        *,
        config: IdCardConfig,
        reason: str,
        actor: str | None = None,
    ) -> IdCardDomain:
        """Replace a card with a new version; the old version is superseded."""
        old = await IdentityCardEngine._get_card(session, institution_id, card_id)
        if old.status in {"REPLACED", "REVOKED"}:
            raise CardStateError(old.status, "replaceable card")
        old_order = await IdentityCardEngine._get_order(session, institution_id, old.order_id)

        # Free both live slots before booking the replacement.
        old_order.status = ORDER_CANCELLED
        old.status = "REPLACED"
        old.note = reason
        await session.flush()

        from app.modules.rfid.registry import RfidRegistryService

        await RfidRegistryService.block_for_logical_card(
            session, institution_id, old.id, reason=f"Card reissued: {reason}", actor=actor
        )

        new_order = await IdentityCardEngine.book_order(
            session,
            institution_id,
            OrderCreate(
                template_id=old_order.template_id,
                person_id=old.person_id,
                person_role=old.person_role,
                customisation=old_order.customisation,
                animation_id=old_order.animation_id,
                source="REISSUE",
            ),
            config,
        )
        new_order.status = "PRODUCED"
        new_card = await IdentityCardEngine.issue(
            session, institution_id, new_order.id, config=config
        )
        new_card.version = old.version + 1
        new_card.note = reason
        await session.flush()
        return new_card

    @staticmethod
    async def revoke(
        session: AsyncSession, institution_id: str, card_id: int, *, reason: str,
        actor: str | None = None,
    ) -> IdCardDomain:
        """Block a card/report it lost, disabling its RFID credential too."""
        card = await IdentityCardEngine._get_card(session, institution_id, card_id)
        if card.status in {"REVOKED", "BLOCKED", "REPLACED", "RETIRED"}:
            raise CardStateError(card.status, "revocable card")
        card.status = "BLOCKED"
        card.note = reason
        await session.flush()

        from app.modules.rfid.registry import RfidRegistryService

        await RfidRegistryService.block_for_logical_card(
            session, institution_id, card.id, reason=reason, actor=actor
        )
        await IdentityCardEngine._event(
            session, institution_id, "CARD_BLOCKED", card=card, actor=actor, reason=reason
        )
        await session.flush()
        return card

    # --------------------------------------------------------------- bulk
    @staticmethod
    def _audience_matches_role(audience: str, person_role: str) -> bool:
        """Students may only receive student_* designs; everyone else professional."""
        is_student_design = audience.startswith("student_")
        return is_student_design if person_role == "student" else not is_student_design

    @staticmethod
    async def bulk_issue(
        session: AsyncSession,
        institution_id: str,
        payload: BulkIssueRequest,
        config: IdCardConfig,
    ) -> list[IdCardDomain]:
        """Backfill existing people, optionally with a different design per person.

        Idempotent: anyone with a live card or live order is skipped. Template
        overrides are validated up-front so a bad row cannot fail midway.
        """
        person_ids = list(dict.fromkeys(payload.person_ids))
        selected = set(person_ids)
        audience = (payload.audience or IdCardConfig.default_audience_for_role(payload.person_role)).strip().lower()
        templates = await IdentityCardEngine.list_templates(
            session, institution_id, audience=audience
        )
        if not templates:
            raise TemplateNotFoundError()

        default_template = templates[0]
        assignments = {
            person_id: template_id
            for person_id, template_id in payload.template_assignments.items()
            if person_id in selected
        }

        template_by_id: dict[int, IdCardTemplate] = {default_template.id: default_template}
        override_ids = {
            template_id
            for template_id in assignments.values()
            if template_id != default_template.id
        }
        if override_ids:
            rows = (
                await session.execute(
                    select(IdCardTemplate).where(
                        IdCardTemplate.id.in_(override_ids),
                        IdCardTemplate.institution_id == institution_id,
                    )
                )
            ).scalars().all()
            found = {template.id: template for template in rows}
            for template_id in sorted(override_ids):
                template = found.get(template_id)
                if template is None:
                    raise TemplateNotFoundError()
                if not template.enabled:
                    raise TemplateDisabledError()
                if template.audience not in config.enabled_audiences:
                    raise AudienceNotAllowedError(template.audience, payload.person_role)
                if not IdentityCardEngine._audience_matches_role(
                    template.audience, payload.person_role
                ):
                    raise AudienceNotAllowedError(template.audience, payload.person_role)
                template_by_id[template_id] = template

        issued: list[IdCardDomain] = []
        for person_id in person_ids:
            if await IdentityCardEngine._has_live_card(session, institution_id, person_id):
                continue
            if await IdentityCardEngine._has_live_order(session, institution_id, person_id):
                continue
            template = template_by_id.get(
                assignments.get(person_id, default_template.id), default_template
            )
            order = await IdentityCardEngine.book_order(
                session,
                institution_id,
                OrderCreate(
                    template_id=template.id,
                    person_id=person_id,
                    person_role=payload.person_role,
                    source=payload.source,
                    created_by=payload.created_by,
                ),
                config,
            )
            issued.append(
                await IdentityCardEngine.issue(session, institution_id, order.id, config=config)
            )
        return issued
