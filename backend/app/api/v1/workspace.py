"""
Workspace API — per-session workspace lifecycle management.

A workspace tracks the collaborative session flow across SmartBoard,
Faculty Mobile, and AdminPanel.
"""

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.v1.auth import get_current_user
from app.core.database import get_session
from app.schemas.workspace_schema import (
    TimelineResponse,
    WorkspaceResponse,
    WorkspaceTransitionRequest,
)
from app.services.workspace_service import WORKSPACE_PHASE_DISPLAY, WorkspaceService

router = APIRouter(prefix="/api/v1/workspace", tags=["workspace"])


@router.get("/{session_id}", response_model=WorkspaceResponse)
async def get_workspace(
    session_id: str,
    db=Depends(get_session),
    current_user=Depends(get_current_user),
):
    workspace = await WorkspaceService(db).get(session_id)
    if not workspace:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No workspace found for session {session_id}",
        )

    return WorkspaceResponse(
        id=workspace.id,
        session_id=workspace.session_id,
        phase=workspace.phase,
        display=WORKSPACE_PHASE_DISPLAY.get(workspace.phase, workspace.phase),
        metadata=workspace.metadata_json or {},
        started_at=workspace.started_at.isoformat() if workspace.started_at else None,
        completed_at=workspace.completed_at.isoformat() if workspace.completed_at else None,
        created_at=workspace.created_at.isoformat() if workspace.created_at else "",
        updated_at=workspace.updated_at.isoformat() if workspace.updated_at else "",
    )


@router.post("/{session_id}/transition", response_model=WorkspaceResponse)
async def transition_workspace(
    session_id: str,
    body: WorkspaceTransitionRequest,
    db=Depends(get_session),
    current_user=Depends(get_current_user),
):
    try:
        workspace = await WorkspaceService(db).transition(
            session_id=session_id,
            target_phase=body.target_phase,
            metadata=body.metadata,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    return WorkspaceResponse(
        id=workspace.id,
        session_id=workspace.session_id,
        phase=workspace.phase,
        display=WORKSPACE_PHASE_DISPLAY.get(workspace.phase, workspace.phase),
        metadata=workspace.metadata_json or {},
        started_at=workspace.started_at.isoformat() if workspace.started_at else None,
        completed_at=workspace.completed_at.isoformat() if workspace.completed_at else None,
        created_at=workspace.created_at.isoformat() if workspace.created_at else "",
        updated_at=workspace.updated_at.isoformat() if workspace.updated_at else "",
    )


@router.get("/{session_id}/timeline", response_model=TimelineResponse)
async def get_workspace_timeline(
    session_id: str,
    db=Depends(get_session),
    current_user=Depends(get_current_user),
):
    events = await WorkspaceService(db).get_timeline(session_id)
    return TimelineResponse(session_id=session_id, events=events)
