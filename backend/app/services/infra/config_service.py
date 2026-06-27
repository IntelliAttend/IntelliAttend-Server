import logging

logger = logging.getLogger(__name__)

class ConfigService:
    @staticmethod
    async def resolve_tenant_id(faculty_id: str) -> str:
        """Resolve tenant ID from faculty ID/email."""
        if not faculty_id:
            return "default"
        if "@" in faculty_id:
            domain = faculty_id.split("@")[-1]
            # e.g., mrcet.ac.in -> mrcet
            return domain.split(".")[0]
        return "mrcet"

    @staticmethod
    async def get_institution_config(tenant_id: str) -> dict | None:
        """Fetch institution scheduling configuration."""
        # Return default configuration with scheduling buffers
        return {
            "scheduling": {
                "window_pre_min": 10,
                "window_post_min": 90
            }
        }
