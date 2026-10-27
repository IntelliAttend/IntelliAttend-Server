"""
Workspace service — manages per-session workspace lifecycle.

A workspace is a parallel state machine that tracks the collaborative session
flow: INITIATED → OTP_VERIFIED → COLLECTING → WRAP_UP → COMPLETED.

The workspace phase runs alongside the existing SessionStatus state machine
(IDLE → PREPARING → IGNITING → ACTIVE → CLOSED) and provides a higher-level
view for the SmartBoard, Faculty App, and AdminPanel.
"""

import uuid
from datetime import UTC, datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.workspace import SessionWorkspace

VALID_TRANSITIONS = {
    "INITIATED": ["OTP_VERIFIED"],
    "OTP_VERIFIED": ["COLLECTING"],
    "COLLECTING": ["WRAP_UP"],
    "WRAP_UP": ["COMPLETED"],
}

WORKSPACE_PHASE_DISPLAY = {
    "INITIATED": "Session Started",
    "OTP_VERIFIED": "Board Connected",
    "COLLECTING": "Taking Attendance",
    "WRAP_UP": "Wrapping Up",
    "COMPLETED": "Completed",
}


class WorkspaceService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_or_create(self, session_id: str) -> SessionWorkspace:
        result = await self.db.execute(
            select(SessionWorkspace).where(SessionWorkspace.session_id == session_id)
        )
        workspace = result.scalar_one_or_none()
        if workspace:
            return workspace

        workspace = SessionWorkspace(
            id=str(uuid.uuid4()),
            session_id=session_id,
            phase="INITIATED",
        )
        self.db.add(workspace)
        await self.db.commit()
        await self.db.refresh(workspace)
        return workspace

    async def get(self, session_id: str) -> SessionWorkspace | None:
        result = await self.db.execute(
            select(SessionWorkspace).where(SessionWorkspace.session_id == session_id)
        )
        return result.scalar_one_or_none()

    async def transition(
        self, session_id: str, target_phase: str, metadata: dict | None = None
    ) -> SessionWorkspace:
        workspace = await self.get_or_create(session_id)

        if target_phase not in VALID_TRANSITIONS.get(workspace.phase, []):
            raise ValueError(
                f"Cannot transition from {workspace.phase} to {target_phase}. "
                f"Allowed: {VALID_TRANSITIONS.get(workspace.phase, [])}"
            )

        now = datetime.now(UTC).replace(tzinfo=None)
        workspace.phase = target_phase
        workspace.updated_at = now

        if metadata:
            current_meta = workspace.metadata_json or {}
            current_meta.update(metadata)
            workspace.metadata_json = current_meta

        if target_phase == "COMPLETED":
            workspace.completed_at = now

        await self.db.commit()
        await self.db.refresh(workspace)
        return workspace

    async def force_set_phase(
        self, session_id: str, phase: str, metadata: dict | None = None
    ) -> SessionWorkspace:
        workspace = await self.get_or_create(session_id)
        now = datetime.now(UTC).replace(tzinfo=None)
        workspace.phase = phase
        workspace.updated_at = now

        if metadata:
            current_meta = workspace.metadata_json or {}
            current_meta.update(metadata)
            workspace.metadata_json = current_meta

        if phase == "COMPLETED" and not workspace.completed_at:
            workspace.completed_at = now

        await self.db.commit()
        await self.db.refresh(workspace)
        return workspace

    async def get_timeline(self, session_id: str) -> list[dict]:
        workspace = await self.get(session_id)
        if not workspace:
            return []

        events = []
        meta = workspace.metadata_json or {}

        events.append(
            {
                "phase": "INITIATED",
                "display": WORKSPACE_PHASE_DISPLAY["INITIATED"],
                "timestamp": workspace.started_at.isoformat() if workspace.started_at else None,
                "metadata": meta.get("initiated", {}),
            }
        )

        phase_order = ["OTP_VERIFIED", "COLLECTING", "WRAP_UP", "COMPLETED"]
        current_idx = phase_order.index(workspace.phase) if workspace.phase in phase_order else -1

        for phase in phase_order:
            phase_idx = phase_order.index(phase)
            phase_meta = meta.get(phase.lower(), {})
            if phase_idx > current_idx:
                continue
            events.append(
                {
                    "phase": phase,
                    "display": WORKSPACE_PHASE_DISPLAY.get(phase, phase),
                    "timestamp": phase_meta.get("timestamp"),
                    "metadata": phase_meta,
                }
            )

        return events

    async def update_metadata(self, session_id: str, metadata: dict) -> SessionWorkspace:
        workspace = await self.get_or_create(session_id)
        current_meta = workspace.metadata_json or {}
        current_meta.update(metadata)
        workspace.metadata_json = current_meta
        workspace.updated_at = datetime.now(UTC).replace(tzinfo=None)
        await self.db.commit()
        await self.db.refresh(workspace)
        return workspace
