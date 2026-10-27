from datetime import datetime

from pydantic import BaseModel


class WorkspaceTransitionRequest(BaseModel):
    target_phase: str
    metadata: dict | None = None


class TimelineEvent(BaseModel):
    phase: str
    display: str
    timestamp: str | None = None
    metadata: dict = {}


class WorkspaceResponse(BaseModel):
    id: str
    session_id: str
    phase: str
    display: str
    metadata: dict
    started_at: str | None = None
    completed_at: str | None = None
    created_at: str
    updated_at: str


class TimelineResponse(BaseModel):
    session_id: str
    events: list[TimelineEvent]
