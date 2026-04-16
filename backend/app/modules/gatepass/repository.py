import logging
from datetime import datetime
from typing import Optional

from google.cloud.firestore import FieldFilter

from app.modules.gatepass.schemas import GatePassStatus
from app.repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)


class GatePassRepository(BaseRepository):
    collection_name = "gate_passes"

    async def get_active_pass_by_roll_number(self, roll_number: str) -> Optional[dict]:
        """Find an active, unexpired pass for a student roll number."""
        try:
            now = datetime.utcnow()
            query = (
                self.db.collection(self.collection_name)
                .where(filter=FieldFilter("student_roll_number", "==", roll_number))
                .where(filter=FieldFilter("status", "==", GatePassStatus.ACTIVE))
                .where(filter=FieldFilter("expires_at", ">", now))
                .limit(1)
            )

            docs = query.stream()
            async for doc in docs:
                data = doc.to_dict()
                data["id"] = doc.id
                return data
            return None
        except Exception as e:
            logger.error(f"Error fetching active pass for {roll_number}: {e}")
            return None

    async def get_by_token_id(self, token_id: str) -> Optional[dict]:
        """Find a pass by its unique token ID."""
        return await self.find_one({"token_id": token_id})


class BoundaryAuditRepository(BaseRepository):
    collection_name = "boundary_audit_logs"


class TokenBlacklistRepository(BaseRepository):
    collection_name = "token_blacklist"

    async def is_blacklisted(self, token_id: str) -> bool:
        """Check if a token ID is in the blacklist."""
        doc = await self.db.collection(self.collection_name).document(token_id).get()
        return doc.exists

    async def blacklist_token(self, token_id: str, expires_at: datetime):
        """Add a token ID to the blacklist with an expiry for TTL."""
        await self.create(
            {"token_id": token_id, "burned_at": datetime.utcnow(), "expires_at": expires_at},
            doc_id=token_id,
        )
