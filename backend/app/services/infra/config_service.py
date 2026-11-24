import logging

logger = logging.getLogger(__name__)


class ConfigService:
    @staticmethod
    async def resolve_tenant_id(faculty_id: str) -> str:
        """Resolve the tenant for the current request — no heuristics.

        The email-domain guess is deleted (MULTITENANCY.md I4). The tenant
        comes from the authenticated TenantContext only. `faculty_id` is kept
        as a parameter so existing callers keep compiling; it is not used to
        infer anything.
        """
        from app.core.tenancy.context import get_required_tenant
        from app.core.tenancy.errors import TenantContextMissingError

        try:
            return get_required_tenant().tenant_id
        except TenantContextMissingError:
            raise ValueError(
                "resolve_tenant_id requires an authenticated request with a "
                "TenantContext — tenant cannot be inferred."
            ) from None

    @staticmethod
    async def get_institution_config(tenant_id: str) -> dict | None:
        """Fetch institution scheduling configuration."""
        # Return default configuration with scheduling buffers
        return {"scheduling": {"window_pre_min": 10, "window_post_min": 90}}
