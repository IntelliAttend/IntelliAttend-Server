from datetime import datetime

from pydantic import BaseModel


class SessionStateResponse(BaseModel):
    session_id: str | None = None
    state: str
    version: int
    server_time: str


class StateChangeResponse(SessionStateResponse):
    otp: str | None = None
    websocket_url: str | None = None
    access_token: str | None = None
    present: int | None = None
    absent: int | None = None
    total: int | None = None


class MetricsResponse(BaseModel):
    session_id: str
    present: int
    absent: int
    total: int
    metrics_version: int
    server_time: str
