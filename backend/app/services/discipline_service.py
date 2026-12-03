"""DisciplineService - what a student did, and what it blocks.

The point of this module is the third exit gate. A transfer certificate
asks whether anything is outstanding against the student. With a discipline
record, that question has an answer instead of a tick box.

A record of a type marked ``blocks_exit`` that is still ``open`` blocks the
certificate. Everything else - a minor attendance note, a resolved warning -
does not.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select, stamp_instance
from app.models.discipline import DisciplineCategory, DisciplineRecord, DisciplineType

logger = logging.getLogger(__name__)


class DisciplineError(Exception):
    """Base class for discipline failures."""


class DisciplineNotFoundError(DisciplineError):
    """No category, type or record matched."""


class DisciplineService:
    """Stateless helpers over the discipline tables."""

    @staticmethod
    async def create_category(
        *,
        code: str,
        name: str,
        sort_order: int = 0,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        if session is not None:
            return await DisciplineService._create_category_in(
                session, code=code, name=name, sort_order=sort_order
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await DisciplineService._create_category_in(
                own, code=code, name=name, sort_order=sort_order
            )
            await own.commit()
            return out

    @staticmethod
    async def _create_category_in(
        session: AsyncSession, *, code: str, name: str, sort_order: int
    ) -> dict[str, Any]:
        existing = (
            await session.execute(
                scope_select(
                    select(DisciplineCategory).where(DisciplineCategory.code == code),
                    DisciplineCategory,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return {"id": existing.id, "code": existing.code, "name": existing.name}
        category = DisciplineCategory(code=code, name=name, sort_order=sort_order, is_active=True)
        stamp_instance(category)
        session.add(category)
        await session.flush()
        return {"id": category.id, "code": category.code, "name": category.name}

    @staticmethod
    async def create_type(
        *,
        category_code: str,
        code: str,
        name: str,
        severity: str = "minor",
        blocks_exit: bool = False,
        sort_order: int = 0,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        if session is not None:
            return await DisciplineService._create_type_in(
                session,
                category_code=category_code,
                code=code,
                name=name,
                severity=severity,
                blocks_exit=blocks_exit,
                sort_order=sort_order,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await DisciplineService._create_type_in(
                own,
                category_code=category_code,
                code=code,
                name=name,
                severity=severity,
                blocks_exit=blocks_exit,
                sort_order=sort_order,
            )
            await own.commit()
            return out

    @staticmethod
    async def _create_type_in(
        session: AsyncSession,
        *,
        category_code: str,
        code: str,
        name: str,
        severity: str,
        blocks_exit: bool,
        sort_order: int,
    ) -> dict[str, Any]:
        category = (
            await session.execute(
                scope_select(
                    select(DisciplineCategory).where(
                        DisciplineCategory.code == category_code
                    ),
                    DisciplineCategory,
                )
            )
        ).scalar_one_or_none()
        if category is None:
            raise DisciplineNotFoundError(f"No discipline category {category_code!r}")
        existing = (
            await session.execute(
                scope_select(
                    select(DisciplineType).where(DisciplineType.code == code),
                    DisciplineType,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            existing = DisciplineType(category_id=category.id, code=code)
            stamp_instance(existing)
            session.add(existing)
        existing.name = name
        existing.severity = severity
        existing.blocks_exit = blocks_exit
        existing.sort_order = sort_order
        existing.is_active = True
        await session.flush()
        return {
            "id": existing.id,
            "code": existing.code,
            "name": existing.name,
            "severity": existing.severity,
            "blocks_exit": existing.blocks_exit,
        }

    @staticmethod
    async def record(
        *,
        student_id: str,
        type_code: str,
        details: str | None = None,
        action_taken: str | None = None,
        occurred_on: str | None = None,
        recorded_by: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Record something against a student."""
        if session is not None:
            return await DisciplineService._record_in(
                session,
                student_id=student_id,
                type_code=type_code,
                details=details,
                action_taken=action_taken,
                occurred_on=occurred_on,
                recorded_by=recorded_by,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await DisciplineService._record_in(
                own,
                student_id=student_id,
                type_code=type_code,
                details=details,
                action_taken=action_taken,
                occurred_on=occurred_on,
                recorded_by=recorded_by,
            )
            await own.commit()
            return out

    @staticmethod
    async def _record_in(
        session: AsyncSession,
        *,
        student_id: str,
        type_code: str,
        details: str | None,
        action_taken: str | None,
        occurred_on: str | None,
        recorded_by: str | None,
    ) -> dict[str, Any]:
        discipline_type = (
            await session.execute(
                scope_select(
                    select(DisciplineType).where(DisciplineType.code == type_code),
                    DisciplineType,
                )
            )
        ).scalar_one_or_none()
        if discipline_type is None:
            raise DisciplineNotFoundError(f"No discipline type {type_code!r}")

        record = DisciplineRecord(
            student_id=student_id,
            type_id=discipline_type.id,
            occurred_on=occurred_on,
            details=details,
            action_taken=action_taken,
            status="open",
            recorded_by=recorded_by,
        )
        stamp_instance(record)
        session.add(record)
        await session.flush()
        return {
            "id": record.id,
            "student_id": student_id,
            "type_code": type_code,
            "severity": discipline_type.severity,
            "blocks_exit": discipline_type.blocks_exit,
            "status": record.status,
        }

    @staticmethod
    async def resolve(
        record_id: str,
        *,
        actor_id: str | None = None,
        comment: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Close a record. A resolved record no longer blocks an exit."""
        if session is not None:
            return await DisciplineService._resolve_in(
                session, record_id, actor_id, comment
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await DisciplineService._resolve_in(own, record_id, actor_id, comment)
            await own.commit()
            return out

    @staticmethod
    async def _resolve_in(
        session: AsyncSession,
        record_id: str,
        actor_id: str | None,
        comment: str | None,
    ) -> dict[str, Any]:
        record = (
            await session.execute(
                scope_select(
                    select(DisciplineRecord).where(DisciplineRecord.id == record_id),
                    DisciplineRecord,
                )
            )
        ).scalar_one_or_none()
        if record is None:
            raise DisciplineNotFoundError(f"No discipline record {record_id!r}")
        record.status = "resolved"
        record.resolved_at = datetime.now(UTC)
        record.resolved_by = actor_id
        if comment:
            record.action_taken = comment
        await session.flush()
        return {"id": record.id, "status": record.status}

    @staticmethod
    async def outstanding_for_exit(
        session: AsyncSession, student_id: str
    ) -> list[dict[str, Any]]:
        """The records that block this student's transfer certificate.

        Only open records whose type is marked ``blocks_exit`` count. The
        rest is a log, not a bar.
        """
        stmt = (
            scope_select(
                select(DisciplineRecord, DisciplineType)
                .join(DisciplineType, DisciplineType.id == DisciplineRecord.type_id)
                .where(
                    DisciplineRecord.student_id == student_id,
                    DisciplineRecord.status == "open",
                    DisciplineType.blocks_exit.is_(True),
                ),
                DisciplineRecord,
            )
        )
        rows = (await session.execute(stmt)).all()
        return [
            {
                "record_id": record.id,
                "type_code": discipline_type.code,
                "type_name": discipline_type.name,
                "severity": discipline_type.severity,
                "occurred_on": record.occurred_on,
                "details": record.details,
            }
            for record, discipline_type in rows
        ]

    @staticmethod
    async def list_for_student(
        session: AsyncSession, student_id: str
    ) -> list[dict[str, Any]]:
        stmt = (
            scope_select(
                select(DisciplineRecord, DisciplineType)
                .join(DisciplineType, DisciplineType.id == DisciplineRecord.type_id)
                .where(DisciplineRecord.student_id == student_id)
                .order_by(DisciplineRecord.created_at.desc()),
                DisciplineRecord,
            )
        )
        rows = (await session.execute(stmt)).all()
        return [
            {
                "id": record.id,
                "type_code": discipline_type.code,
                "type_name": discipline_type.name,
                "severity": discipline_type.severity,
                "status": record.status,
                "details": record.details,
                "occurred_on": record.occurred_on,
                "resolved_at": record.resolved_at.isoformat()
                if record.resolved_at
                else None,
            }
            for record, discipline_type in rows
        ]


__all__ = ["DisciplineError", "DisciplineNotFoundError", "DisciplineService"]
