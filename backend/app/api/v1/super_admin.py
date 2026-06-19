from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.constants import UserRole
from app.core.security import get_current_user
from app.schemas.auth_schema import UserProfile
from app.schemas.super_admin_schema import (
    AdminUserCreate,
    AuditLogResponse,
    GlobalConfigUpdate,
    TenantCreate,
    TenantResponse,
    TenantUpdate,
)
from app.services.admin_management_service import AdminManagementService
from app.services.audit_service import AuditService
from app.services.config_service import ConfigService
from app.services.tenant_service import TenantService

router = APIRouter()


# Dependency to check if user is Super Admin
def verify_super_admin(current_user: UserProfile = Depends(get_current_user)):
    if current_user.role != UserRole.SUPER_ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access Denied: Super Admin privileges required",
        )
    return current_user


@router.post("/tenants", response_model=dict[str, str])
async def create_tenant(data: TenantCreate, user: UserProfile = Depends(verify_super_admin)):
    """
    Onboard a new College Tenant.
    """
    try:
        tenant_id = await TenantService.onboard_tenant(data.dict(), actor_id=user.user_id)
        return {"success": "True", "tenant_id": tenant_id}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=e.args[0] if e.args else "Validation error.")
    except Exception as e:
        logger.error("create_tenant failed: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail="An internal error occurred.")


@router.get("/tenants", response_model=list[TenantResponse])
async def list_tenants(user: dict = Depends(verify_super_admin)):
    """
    List all registered tenants.
    """
    return await TenantService.list_tenants()


@router.patch("/tenants/{tenant_id}")
async def update_tenant(
    tenant_id: str, data: TenantUpdate, user: UserProfile = Depends(verify_super_admin)
):
    """
    Update tenant status or tier.
    """
    if data.status:
        try:
            await TenantService.update_tenant_status(tenant_id, data.status, actor_id=user.user_id)
        except ValueError as e:
            raise HTTPException(status_code=404, detail=e.args[0] if e.args else "Not found.")
    return {"success": "True", "message": "Tenant updated"}


@router.get("/configs")
async def get_global_configs(user: UserProfile = Depends(verify_super_admin)):
    """
    Get current global system configurations.
    """
    return await ConfigService.get_global_config()


@router.put("/configs")
async def update_global_configs(
    updates: GlobalConfigUpdate, user: UserProfile = Depends(verify_super_admin)
):
    """
    Update global system configurations.
    """
    cleaned_updates = {k: v for k, v in updates.dict().items() if v is not None}
    return await ConfigService.update_config(cleaned_updates, actor_id=user.user_id)


@router.get("/audit-logs", response_model=list[AuditLogResponse])
async def get_audit_logs(
    limit: int = 50,
    actor_id: str = None,
    resource: str = None,
    user: UserProfile = Depends(verify_super_admin),
):
    """
    Retrieve immutable audit logs.
    """
    return await AuditService.get_logs(limit=limit, actor_id=actor_id, resource=resource)


@router.post("/admins", response_model=dict[str, str])
async def create_admin(data: AdminUserCreate, user: UserProfile = Depends(verify_super_admin)):
    """
    Create a new Admin or Super Admin user.
    """
    try:
        admin_id = await AdminManagementService.create_admin_user(data, actor_id=user.user_id)
        return {"success": "True", "admin_id": admin_id}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=e.args[0] if e.args else "Validation error.")
    except Exception as e:
        logger.error("create_admin failed: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail="An internal error occurred.")


@router.get("/admins", response_model=list[dict[str, Any]])
async def list_admins(user: UserProfile = Depends(verify_super_admin)):
    """
    List all administrative users.
    """
    return await AdminManagementService.list_admins()
