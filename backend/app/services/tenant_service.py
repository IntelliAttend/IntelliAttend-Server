import logging
from typing import Any, Dict, Optional

from app.core.firebase import SERVER_TIMESTAMP, db
from app.services.audit_service import AuditService

logger = logging.getLogger(__name__)


class TenantService:
    """
    Service for managing College Tenants (Institutions).
    """

    COLLECTION_TENANTS = "campuses"  # Mapping 'Tenants' to existing 'campuses' collection logic for now, but treating them as tenants

    @staticmethod
    async def onboard_tenant(data: Dict[str, Any], actor_id: str) -> str:
        """
        Register a new college/tenant.
        """
        # Generate Tenant ID
        tenant_id = data.get("short_name", "").lower().replace(" ", "_")
        if not tenant_id:
            raise ValueError("Short name is required to generate Tenant ID")

        doc_ref = db.collection(TenantService.COLLECTION_TENANTS).document(tenant_id)

        doc_snap = await doc_ref.get()
        if doc_snap.exists:
            raise ValueError(f"Tenant {tenant_id} already exists")

        tenant_data = {
            "name": data.get("full_name"),
            "tenant_id": tenant_id,
            "address": data.get("address"),
            "contact_email": data.get("contact_email"),
            "subscription_tier": data.get("tier", "standard"),
            "status": "ACTIVE",
            "region": data.get("region", "Asia/Kolkata"),
            "created_at": SERVER_TIMESTAMP,
            "created_by": actor_id,
            "settings": {
                "max_students": data.get("max_students", 1000),
                "features_enabled": ["attendance", "analytics"],
            },
        }

        # Save to Firestore
        await doc_ref.set(tenant_data)

        # Audit
        await AuditService.log_action(
            actor_id=actor_id,
            action_type="CREATE",
            resource="TENANT",
            resource_id=tenant_id,
            details={"name": tenant_data["name"], "tier": tenant_data["subscription_tier"]},
        )

        logger.info(f"Tenant created: {tenant_id}")
        return tenant_id

    @staticmethod
    async def list_tenants() -> list[dict]:
        """
        List all tenants.
        """
        docs = db.collection(TenantService.COLLECTION_TENANTS).stream()
        results = []
        async for doc in docs:
            results.append({"tenant_id": doc.id, **doc.to_dict()})
        return results

    @staticmethod
    async def update_tenant_status(tenant_id: str, status: str, actor_id: str) -> bool:
        """
        Suspend or Activate a tenant.
        """
        valid_statuses = ["ACTIVE", "SUSPENDED", "ARCHIVED"]
        if status not in valid_statuses:
            raise ValueError(f"Invalid status: {status}")

        doc_ref = db.collection(TenantService.COLLECTION_TENANTS).document(tenant_id)
        doc_snap = await doc_ref.get()
        if not doc_snap.exists:
            raise ValueError("Tenant not found")

        await doc_ref.update(
            {"status": status, "updated_at": SERVER_TIMESTAMP, "updated_by": actor_id}
        )

        # Audit
        await AuditService.log_action(
            actor_id=actor_id,
            action_type="UPDATE_STATUS",
            resource="TENANT",
            resource_id=tenant_id,
            details={"new_status": status},
        )

        return True

    @staticmethod
    async def get_tenant_details(tenant_id: str) -> Optional[Dict[str, Any]]:
        doc = await db.collection(TenantService.COLLECTION_TENANTS).document(tenant_id).get()
        if doc.exists:
            return {"tenant_id": doc.id, **doc.to_dict()}
        return None

