"""ChecklistService - the generic issue/collect checklist engine.

One set of tables and one service cover every place a school hands something
over or takes something back:

  admission onboarding   issue: books, uniform, ID card     collect: fees, documents
  fee counter            collect: cash, cheque
  hostel desk            issue: bedding, key                collect: damage
  issue desk             issue: certificate
  exam hall              collect: hall ticket

Usage
-----
    instance = await ChecklistService.open(
        template_code="admission.issue",
        subject_type="admission",
        subject_id=admission.id,
        created_by=ctx.user_id,
    )

    await ChecklistService.complete_item(
        instance_id=instance["id"],
        item_key="id_card",
        status="done",
        actor_id=ctx.user_id,
        remark="issued at the desk",
    )

    await ChecklistService.close(instance_id=instance["id"], actor_id=ctx.user_id)
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select, stamp_instance
from app.models.checklist import ChecklistInstance, ChecklistItem, ChecklistTemplate

logger = logging.getLogger(__name__)

# An item may only end in one of these.
FINAL_ITEM_STATUSES = ("done", "waived", "not_applicable")


class ChecklistError(Exception):
    """Base class for checklist failures."""


class ChecklistNotFoundError(ChecklistError):
    """No template, instance or item matched."""


class ChecklistItemError(ChecklistError):
    """The item cannot move to the requested state."""


class ChecklistService:
    """Stateless helpers over the checklist tables."""

    # ------------------------------------------------------------------
    # templates
    # ------------------------------------------------------------------
    @staticmethod
    async def upsert_template(
        *,
        code: str,
        name: str,
        family: str = "issue",
        module_code: str = "attendance_core",
        items: list[dict[str, Any]] | None = None,
        institution_id: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Create or update a template. Idempotent on ``code``."""
        if session is not None:
            return await ChecklistService._upsert_template_in(
                session,
                code=code,
                name=name,
                family=family,
                module_code=module_code,
                items=items or [],
                institution_id=institution_id,
            )

        factory = get_session_factory()
        async with factory() as own:
            result = await ChecklistService._upsert_template_in(
                own,
                code=code,
                name=name,
                family=family,
                module_code=module_code,
                items=items or [],
                institution_id=institution_id,
            )
            await own.commit()
            return result

    @staticmethod
    async def _upsert_template_in(
        session: AsyncSession,
        *,
        code: str,
        name: str,
        family: str,
        module_code: str,
        items: list[dict[str, Any]],
        institution_id: str | None,
    ) -> dict[str, Any]:
        stmt = scope_select(
            select(ChecklistTemplate).where(ChecklistTemplate.code == code),
            ChecklistTemplate,
        )
        template = (await session.execute(stmt)).scalar_one_or_none()
        if template is None:
            template = ChecklistTemplate(
                code=code,
                name=name,
                family=family,
                module_code=module_code,
                items=items,
                is_active=True,
            )
            stamp_instance(template)
            session.add(template)
        else:
            template.name = name
            template.family = family
            template.module_code = module_code
            template.items = items
            template.is_active = True
        await session.flush()
        return {
            "id": template.id,
            "code": template.code,
            "name": template.name,
            "family": template.family,
            "items": template.items,
        }

    @staticmethod
    async def list_templates(
        session: AsyncSession, family: str | None = None
    ) -> list[ChecklistTemplate]:
        stmt = scope_select(
            select(ChecklistTemplate).where(ChecklistTemplate.is_active.is_(True)),
            ChecklistTemplate,
        )
        if family:
            stmt = stmt.where(ChecklistTemplate.family == family)
        return list((await session.execute(stmt.order_by(ChecklistTemplate.code))).scalars().all())

    # ------------------------------------------------------------------
    # instances
    # ------------------------------------------------------------------
    @staticmethod
    async def open(
        *,
        template_code: str,
        subject_type: str,
        subject_id: str,
        created_by: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Open a checklist for a subject.

        Re-opening a subject that already has an open instance of the same
        template returns the existing one rather than duplicating it.
        """
        if session is not None:
            return await ChecklistService._open_in(
                session,
                template_code=template_code,
                subject_type=subject_type,
                subject_id=subject_id,
                created_by=created_by,
            )

        factory = get_session_factory()
        async with factory() as own:
            result = await ChecklistService._open_in(
                own,
                template_code=template_code,
                subject_type=subject_type,
                subject_id=subject_id,
                created_by=created_by,
            )
            await own.commit()
            return result

    @staticmethod
    async def _open_in(
        session: AsyncSession,
        *,
        template_code: str,
        subject_type: str,
        subject_id: str,
        created_by: str | None,
    ) -> dict[str, Any]:
        existing = (
            await session.execute(
                scope_select(
                    select(ChecklistInstance).where(
                        ChecklistInstance.template_code == template_code,
                        ChecklistInstance.subject_type == subject_type,
                        ChecklistInstance.subject_id == subject_id,
                        ChecklistInstance.status == "open",
                    ),
                    ChecklistInstance,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            items = await ChecklistService._items_for(session, existing.id)
            return {
                "id": existing.id,
                "template_code": existing.template_code,
                "family": existing.family,
                "status": existing.status,
                "items": items,
            }

        template = (
            await session.execute(
                scope_select(
                    select(ChecklistTemplate).where(ChecklistTemplate.code == template_code),
                    ChecklistTemplate,
                )
            )
        ).scalar_one_or_none()
        if template is None:
            raise ChecklistNotFoundError(f"No checklist template {template_code!r}")

        instance = ChecklistInstance(
            template_code=template.code,
            family=template.family,
            subject_type=subject_type,
            subject_id=str(subject_id),
            status="open",
            created_by=created_by,
        )
        stamp_instance(instance)
        session.add(instance)
        await session.flush()

        for order, spec in enumerate(template.items or []):
            key = str(spec.get("key") or spec.get("label") or order)
            item = ChecklistItem(
                instance_id=instance.id,
                item_key=key,
                label=str(spec.get("label") or key),
                is_required=bool(spec.get("required", True)),
                status="pending",
                order=order,
            )
            # Items are tenant-owned too - an unstamped row is invisible to
            # scope_select, so the checklist would look empty on read.
            stamp_instance(item)
            session.add(item)
        await session.flush()
        await session.refresh(instance)

        items = await ChecklistService._items_for(session, instance.id)
        return {
            "id": instance.id,
            "template_code": instance.template_code,
            "family": instance.family,
            "status": instance.status,
            "items": items,
        }

    @staticmethod
    async def _items_for(session: AsyncSession, instance_id: str) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                scope_select(select(ChecklistItem), ChecklistItem)
                .where(ChecklistItem.instance_id == instance_id)
                .order_by(ChecklistItem.order)
            )
        ).scalars().all()
        return [
            {
                "id": i.id,
                "item_key": i.item_key,
                "label": i.label,
                "is_required": i.is_required,
                "status": i.status,
                "remark": i.remark,
                "completed_by": i.completed_by,
                "completed_at": i.completed_at.isoformat() if i.completed_at else None,
            }
            for i in rows
        ]

    @staticmethod
    async def list_for_subject(
        session: AsyncSession, subject_type: str, subject_id: str
    ) -> list[dict[str, Any]]:
        """Every checklist opened against one subject."""
        rows = (
            await session.execute(
                scope_select(
                    select(ChecklistInstance).where(
                        ChecklistInstance.subject_type == subject_type,
                        ChecklistInstance.subject_id == str(subject_id),
                    ),
                    ChecklistInstance,
                )
            )
        ).scalars().all()
        return [
            {
                "id": r.id,
                "template_code": r.template_code,
                "family": r.family,
                "status": r.status,
                "closed_at": r.closed_at,
            }
            for r in rows
        ]

    @staticmethod
    async def get_instance(session: AsyncSession, instance_id: str) -> dict[str, Any] | None:
        instance = (
            await session.execute(
                scope_select(
                    select(ChecklistInstance).where(ChecklistInstance.id == instance_id),
                    ChecklistInstance,
                )
            )
        ).scalar_one_or_none()
        if instance is None:
            return None
        items = await ChecklistService._items_for(session, instance.id)
        return {
            "id": instance.id,
            "template_code": instance.template_code,
            "family": instance.family,
            "subject_type": instance.subject_type,
            "subject_id": instance.subject_id,
            "status": instance.status,
            "closed_at": instance.closed_at,
            "items": items,
        }

    # ------------------------------------------------------------------
    # items
    # ------------------------------------------------------------------
    @staticmethod
    async def complete_item(
        *,
        instance_id: str,
        item_key: str,
        status: str = "done",
        actor_id: str | None = None,
        remark: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Move one item to a final status."""
        if session is not None:
            return await ChecklistService._complete_item_in(
                session,
                instance_id=instance_id,
                item_key=item_key,
                status=status,
                actor_id=actor_id,
                remark=remark,
            )

        factory = get_session_factory()
        async with factory() as own:
            result = await ChecklistService._complete_item_in(
                own,
                instance_id=instance_id,
                item_key=item_key,
                status=status,
                actor_id=actor_id,
                remark=remark,
            )
            await own.commit()
            return result

    @staticmethod
    async def _complete_item_in(
        session: AsyncSession,
        *,
        instance_id: str,
        item_key: str,
        status: str,
        actor_id: str | None,
        remark: str | None,
    ) -> dict[str, Any]:
        if status not in FINAL_ITEM_STATUSES:
            raise ChecklistItemError(
                f"Item status must be one of {FINAL_ITEM_STATUSES}, got {status!r}"
            )

        item = (
            await session.execute(
                scope_select(
                    select(ChecklistItem).where(
                        ChecklistItem.instance_id == instance_id,
                        ChecklistItem.item_key == item_key,
                    ),
                    ChecklistItem,
                )
            )
        ).scalar_one_or_none()
        if item is None:
            raise ChecklistNotFoundError(f"No item {item_key!r} on checklist {instance_id!r}")

        instance = (
            await session.execute(
                scope_select(
                    select(ChecklistInstance).where(ChecklistInstance.id == instance_id),
                    ChecklistInstance,
                )
            )
        ).scalar_one_or_none()
        if instance is None:
            raise ChecklistNotFoundError(f"No checklist {instance_id!r}")
        if instance.status != "open":
            raise ChecklistItemError("Checklist is closed")

        item.status = status
        item.remark = remark
        item.completed_by = actor_id
        item.completed_at = datetime.now(UTC)
        await session.flush()

        return {
            "id": item.id,
            "item_key": item.item_key,
            "status": item.status,
            "remark": item.remark,
            "completed_at": item.completed_at.isoformat() if item.completed_at else None,
        }

    # ------------------------------------------------------------------
    # closing
    # ------------------------------------------------------------------
    @staticmethod
    async def close(
        *,
        instance_id: str,
        actor_id: str | None = None,
        allow_incomplete: bool = False,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Close a checklist.

        By default every required item must be finished. This is the gate
        that stops a transfer certificate being issued while books are still
        out - the thing SKOOL4U does not do.
        """
        if session is not None:
            return await ChecklistService._close_in(
                session,
                instance_id=instance_id,
                actor_id=actor_id,
                allow_incomplete=allow_incomplete,
            )

        factory = get_session_factory()
        async with factory() as own:
            result = await ChecklistService._close_in(
                own,
                instance_id=instance_id,
                actor_id=actor_id,
                allow_incomplete=allow_incomplete,
            )
            await own.commit()
            return result

    @staticmethod
    async def _close_in(
        session: AsyncSession,
        *,
        instance_id: str,
        actor_id: str | None,
        allow_incomplete: bool,
    ) -> dict[str, Any]:
        instance = (
            await session.execute(
                scope_select(
                    select(ChecklistInstance).where(ChecklistInstance.id == instance_id),
                    ChecklistInstance,
                )
            )
        ).scalar_one_or_none()
        if instance is None:
            raise ChecklistNotFoundError(f"No checklist {instance_id!r}")
        if instance.status == "closed":
            return {"id": instance.id, "status": "closed", "outstanding": []}

        rows = (
            await session.execute(
                scope_select(select(ChecklistItem), ChecklistItem).where(ChecklistItem.instance_id == instance_id)
            )
        ).scalars().all()
        outstanding = [
            {"item_key": i.item_key, "label": i.label, "is_required": i.is_required}
            for i in rows
            if i.is_required and i.status == "pending"
        ]
        if outstanding and not allow_incomplete:
            raise ChecklistItemError(
                f"{len(outstanding)} required item(s) outstanding: "
                + ", ".join(o["item_key"] for o in outstanding)
            )

        instance.status = "closed"
        instance.closed_by = actor_id
        instance.closed_at = datetime.now(UTC)
        await session.flush()
        return {"id": instance.id, "status": "closed", "outstanding": outstanding}

    @staticmethod
    async def progress(session: AsyncSession, instance_id: str) -> dict[str, Any]:
        """How far along is this checklist?"""
        rows = (
            await session.execute(
                scope_select(select(ChecklistItem), ChecklistItem).where(ChecklistItem.instance_id == instance_id)
            )
        ).scalars().all()
        total = len(rows)
        done = sum(1 for i in rows if i.status in FINAL_ITEM_STATUSES)
        required_open = sum(1 for i in rows if i.is_required and i.status == "pending")
        return {
            "total": total,
            "done": done,
            "pending": total - done,
            "required_outstanding": required_open,
            "complete": total > 0 and required_open == 0,
        }


__all__ = [
    "ChecklistError",
    "ChecklistItemError",
    "ChecklistNotFoundError",
    "ChecklistService",
]
