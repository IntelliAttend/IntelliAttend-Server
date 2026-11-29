"""Tenant-configured scheduled action administration and resolution."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, time
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timekernel.actions import (
    ACTION_STATUSES,
    CALENDAR_ACTIONS,
    TRIGGER_TYPES,
    validate_action_payload,
)

ACTION_STATUS_VALUES = set(ACTION_STATUSES)


class CalendarActionError(ValueError):
    """Invalid calendar action data."""


@dataclass(frozen=True)
class CalendarActionInput:
    name: str
    action_type: str
    module_code: str
    trigger_type: str = "time"
    trigger_date: date | None = None
    trigger_time: time | None = None
    source_code: str | None = None
    scope_type: str = "institution"
    scope_id: str | None = None
    conditions: dict[str, Any] | None = None
    payload: dict[str, Any] | None = None
    enabled: bool = True
    status: str = "published"

    def validate(self) -> dict[str, Any]:
        spec = CALENDAR_ACTIONS.get(self.action_type)
        if spec is None:
            raise CalendarActionError(f"Unknown action_type: {self.action_type!r}")
        if not self.name or not self.name.strip():
            raise CalendarActionError("name must not be empty")
        if self.trigger_type not in TRIGGER_TYPES:
            raise CalendarActionError(f"trigger_type must be one of {sorted(TRIGGER_TYPES)}")
        if self.trigger_type == "time" and (self.trigger_date is None or self.trigger_time is None):
            raise CalendarActionError("time triggers require trigger_date and trigger_time")
        if self.trigger_type == "calendar_event" and not self.source_code:
            raise CalendarActionError("calendar_event triggers require source_code")
        if self.status not in ACTION_STATUS_VALUES:
            raise CalendarActionError(f"status must be one of {sorted(ACTION_STATUS_VALUES)}")
        if self.module_code != spec.module:
            raise CalendarActionError(
                f"module_code must be {spec.module!r} for {self.action_type}"
            )
        try:
            return validate_action_payload(self.action_type, self.payload)
        except Exception as exc:
            raise CalendarActionError(str(exc)) from exc


def assert_action_authority(ctx: Any, action_type: str) -> None:
    spec = CALENDAR_ACTIONS.get(action_type)
    role = (getattr(ctx, "role", "") or "").lower()
    if spec is None or role not in spec.authority_roles:
        raise PermissionError(f"Role {role!r} may not manage action {action_type!r}")


class CalendarActionService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def serialize(row: Any) -> dict[str, Any]:
        return {
            "id": row.id,
            "institution_id": row.institution_id,
            "name": row.name,
            "action_type": row.action_type,
            "module_code": row.module_code,
            "trigger_type": row.trigger_type,
            "trigger_date": row.trigger_date.isoformat() if row.trigger_date else None,
            "trigger_time": row.trigger_time.strftime("%H:%M") if row.trigger_time else None,
            "source_code": row.source_code,
            "scope_type": row.scope_type,
            "scope_id": row.scope_id,
            "conditions": row.conditions or {},
            "payload": row.payload or {},
            "enabled": bool(row.enabled),
            "status": row.status,
            "version_no": row.version_no,
            "last_dispatched_on": (
                row.last_dispatched_on.isoformat() if row.last_dispatched_on else None
            ),
            "dispatch_count": row.dispatch_count,
            "created_by": row.created_by,
        }

    def _apply(self, row: Any, data: CalendarActionInput, payload: dict, created_by: str) -> None:
        spec = CALENDAR_ACTIONS[data.action_type]
        row.name = data.name.strip()
        row.action_type = data.action_type
        row.module_code = data.module_code
        row.trigger_type = data.trigger_type
        row.trigger_date = data.trigger_date
        row.trigger_time = data.trigger_time
        row.source_code = data.source_code
        row.scope_type = data.scope_type
        row.scope_id = data.scope_id
        row.conditions = data.conditions or {}
        row.payload = payload
        row.enabled = data.enabled
        row.status = data.status
        row.authority_roles = sorted(spec.authority_roles)
        row.created_by = created_by or None

    async def create(
        self, tenant_id: str, data: CalendarActionInput, created_by: str
    ) -> dict[str, Any]:
        payload = data.validate()
        from app.models.calendar_action import CalendarAction

        row = CalendarAction(institution_id=tenant_id, version_no=1)
        self._apply(row, data, payload, created_by)
        self.session.add(row)
        await self.session.commit()
        await self.session.refresh(row)
        return self.serialize(row)

    async def update(
        self, tenant_id: str, action_id: int, data: CalendarActionInput, created_by: str
    ) -> dict[str, Any]:
        payload = data.validate()
        row = await self._get(tenant_id, action_id)
        if row is None:
            raise LookupError("Calendar action not found")
        self._apply(row, data, payload, created_by)
        row.version_no += 1
        await self.session.commit()
        await self.session.refresh(row)
        return self.serialize(row)

    async def _get(self, tenant_id: str, action_id: int) -> Any | None:
        from app.models.calendar_action import CalendarAction

        return await self.session.scalar(
            select(CalendarAction).where(
                CalendarAction.id == action_id,
                CalendarAction.institution_id == tenant_id,
            )
        )

    async def list(self, tenant_id: str) -> list[dict[str, Any]]:
        from app.models.calendar_action import CalendarAction

        rows = (
            await self.session.scalars(
                select(CalendarAction)
                .where(CalendarAction.institution_id == tenant_id)
                .order_by(CalendarAction.trigger_date, CalendarAction.id)
            )
        ).all()
        return [self.serialize(row) for row in rows]

    async def due(
        self,
        tenant_id: str,
        day: date,
        at_time: time,
        day_profile: dict[str, Any] | None = None,
        enabled_modules: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Actions whose trigger is satisfied at this local date/time."""
        from app.models.calendar_action import CalendarAction

        rows = (
            await self.session.scalars(
                select(CalendarAction).where(
                    CalendarAction.institution_id == tenant_id,
                    CalendarAction.enabled.is_(True),
                    CalendarAction.status == "published",
                )
            )
        ).all()

        active_sources: set[str] = set()
        if day_profile:
            active_sources.update(
                item.get("source_code") for item in day_profile.get("agenda", []) if item.get("source_code")
            )
            active_sources.update(
                item.get("category_code") for item in day_profile.get("declarations", []) if item.get("category_code")
            )

        result: list[dict[str, Any]] = []
        for row in rows:
            if enabled_modules is not None and row.module_code not in enabled_modules:
                continue
            if row.trigger_type == "time":
                if row.trigger_date != day or row.trigger_time > at_time:
                    continue
            elif row.trigger_type == "calendar_event":
                if row.source_code not in active_sources:
                    continue
            elif row.trigger_type == "threshold":
                # Threshold actions are evaluated by their owning module; expose
                # them as configurable but never auto-dispatch from time alone.
                continue
            result.append(self.serialize(row))
        return result

    async def dispatch(
        self, tenant_id: str, action_id: int, day: date
    ) -> dict[str, Any]:
        """Mark an action dispatched once per local date (idempotency gate)."""
        row = await self._get(tenant_id, action_id)
        if row is None:
            raise LookupError("Calendar action not found")
        if row.last_dispatched_on != day:
            row.last_dispatched_on = day
            row.dispatch_count += 1
            await self.session.commit()
            await self.session.refresh(row)
        return self.serialize(row)

    async def delete(self, tenant_id: str, action_id: int) -> bool:
        row = await self._get(tenant_id, action_id)
        if row is None:
            return False
        await self.session.delete(row)
        await self.session.commit()
        return True
