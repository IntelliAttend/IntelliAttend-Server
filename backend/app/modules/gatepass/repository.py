import logging
from datetime import datetime, timezone
from typing import Optional

from app.modules.gatepass.schemas import GatePassStatus
from app.repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)


class GatePassRepository(BaseRepository):
    collection_name = "gate_passes"

    async def get_active_pass_by_roll_number(self, roll_number: str) -> Optional[dict]:
        try:
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            results = await self.find_many(filters={
                "student_roll_number": roll_number,
                "status": GatePassStatus.ACTIVE,
            })
            for doc in results:
                expires_at = doc.get("expires_at")
                if expires_at:
                    if hasattr(expires_at, "timestamp"):
                        if expires_at.timestamp() < now.timestamp():
                            continue
                    elif isinstance(expires_at, datetime):
                        if expires_at < now:
                            continue
                return doc
            return None
        except Exception as e:
            logger.error(f"Error fetching active pass for {roll_number}: {e}")
            return None

    async def get_by_token_id(self, token_id: str) -> Optional[dict]:
        return await self.find_one({"token_id": token_id})


class BoundaryAuditRepository(BaseRepository):
    collection_name = "boundary_audit_logs"


class TokenBlacklistRepository(BaseRepository):
    collection_name = "token_blacklist"

    async def is_blacklisted(self, token_id: str) -> bool:
        doc = await self.get_by_id(token_id)
        return doc is not None

    async def blacklist_token(self, token_id: str, expires_at: datetime):
        await self.create(
            {"token_id": token_id, "burned_at": datetime.now(timezone.utc), "expires_at": expires_at},
            doc_id=token_id,
        )
