"""
Base Repository - Abstract base class for all repositories
Provides common CRUD operations and query utilities
"""

import logging
from typing import Any, Generic, TypeVar

from google.cloud.firestore import AsyncClient, FieldFilter

from app.core import firebase

logger = logging.getLogger(__name__)

T = TypeVar("T")


class BaseRepository(Generic[T]):
    """
    Abstract base repository providing common database operations

    All concrete repositories should inherit from this class and specify:
    - collection_name: Firestore collection name
    - model_class: Pydantic model for data validation (optional)
    """

    collection_name: str = None

    def __init__(self, db: AsyncClient = None):
        """
        Initialize repository with Firestore client

        Args:
            db: AsyncClient instance (defaults to global firebase.db)
        """
        self.db = db or firebase.db
        if not self.collection_name:
            raise ValueError(f"{self.__class__.__name__} must define collection_name")

    async def get_by_id(self, doc_id: str) -> dict[str, Any] | None:
        """
        Get document by ID

        Args:
            doc_id: Document identifier

        Returns:
            Document data as dict or None if not found
        """
        try:
            doc_ref = self.db.collection(self.collection_name).document(doc_id)
            doc = await doc_ref.get()

            if doc.exists:
                data = doc.to_dict()
                data["id"] = doc.id
                return data
            return None
        except Exception as e:
            logger.error("Error fetching document %s from %s: %s", doc_id, self.collection_name, e)
            raise

    async def create(self, data: dict[str, Any], doc_id: str | None = None) -> str:
        """
        Create new document

        Args:
            data: Document data
            doc_id: Optional document ID (auto-generated if not provided)

        Returns:
            Created document ID
        """
        try:
            if doc_id:
                doc_ref = self.db.collection(self.collection_name).document(doc_id)
                await doc_ref.set(data)
                return doc_id
            else:
                doc_ref = await self.db.collection(self.collection_name).add(data)
                return doc_ref[1].id
        except Exception as e:
            logger.error("Error creating document in %s: %s", self.collection_name, e)
            raise

    async def update(self, doc_id: str, data: dict[str, Any]) -> None:
        """
        Update existing document

        Args:
            doc_id: Document identifier
            data: Fields to update
        """
        try:
            doc_ref = self.db.collection(self.collection_name).document(doc_id)
            await doc_ref.update(data)
        except Exception as e:
            logger.error("Error updating document %s in %s: %s", doc_id, self.collection_name, e)
            raise

    async def delete(self, doc_id: str) -> None:
        """
        Delete document

        Args:
            doc_id: Document identifier
        """
        try:
            doc_ref = self.db.collection(self.collection_name).document(doc_id)
            await doc_ref.delete()
        except Exception as e:
            logger.error("Error deleting document %s from %s: %s", doc_id, self.collection_name, e)
            raise

    async def find_one(self, filters: dict[str, Any]) -> dict[str, Any] | None:
        """
        Find single document matching filters

        Args:
            filters: Field equality filters (e.g., {"email": "user@example.com"})

        Returns:
            First matching document or None
        """
        try:
            query = self.db.collection(self.collection_name)

            for field, value in filters.items():
                query = query.where(filter=FieldFilter(field, "==", value))

            query = query.limit(1)
            docs = query.stream()

            async for doc in docs:
                data = doc.to_dict()
                data["id"] = doc.id
                return data

            return None
        except Exception as e:
            logger.error(
                "Error finding document in %s with filters %s: %s", self.collection_name, filters, e
            )
            raise

    async def find_many(
        self,
        filters: dict[str, Any] | None = None,
        limit: int | None = None,
        order_by: str | None = None,
        descending: bool = False,
    ) -> list[dict[str, Any]]:
        """
        Find multiple documents matching filters

        Args:
            filters: Field equality filters
            limit: Maximum number of results
            order_by: Field to order by
            descending: Sort descending if True

        Returns:
            List of matching documents
        """
        try:
            query = self.db.collection(self.collection_name)

            if filters:
                for field, value in filters.items():
                    query = query.where(filter=FieldFilter(field, "==", value))

            if order_by:
                from google.cloud.firestore import Query

                direction = Query.DESCENDING if descending else Query.ASCENDING
                query = query.order_by(order_by, direction=direction)

            if limit:
                query = query.limit(limit)

            results = []
            docs = query.stream()

            async for doc in docs:
                data = doc.to_dict()
                data["id"] = doc.id
                results.append(data)

            return results
        except Exception as e:
            logger.error("Error finding documents in %s: %s", self.collection_name, e)
            raise

    async def exists(self, doc_id: str) -> bool:
        """
        Check if document exists without loading the full document content

        Args:
            doc_id: Document identifier

        Returns:
            True if exists, False otherwise
        """
        try:
            doc_ref = self.db.collection(self.collection_name).document(doc_id)
            doc = await doc_ref.get(field_paths=["__name__"])
            return doc.exists
        except Exception as e:
            logger.error("Error checking existence of document %s in %s: %s", doc_id, self.collection_name, e)
            raise
