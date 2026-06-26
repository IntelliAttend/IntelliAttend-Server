"""
Base Repository — SQLAlchemy async CRUD for PostgreSQL.

All concrete repositories inherit from this class.

Usage:
    class UserRepository(BaseRepository[User]):
        model_class = User

        async def get_by_email(self, email: str) -> User | None:
            async with self.session_factory() as session:
                return await session.execute(
                    select(User).where(User.email == email)
                ).scalar_one_or_none()
"""

import logging
from typing import Any, Generic, TypeVar

from sqlalchemy import delete as sa_delete
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory

logger = logging.getLogger(__name__)

T = TypeVar("T")


class BaseRepository(Generic[T]):
    """PostgreSQL-backed async repository with common CRUD operations.

    Subclasses must set:
        model_class: SQLAlchemy ORM model class
    """

    model_class: type[T] = None  # type: ignore

    def __init__(self):
        self.session_factory = get_session_factory()

    async def _session(self) -> AsyncSession:
        """Convenience: yield an async session (use with ``async with``)."""
        async with self.session_factory() as session:
            yield session

    # ── Read ──────────────────────────────────────────────────────────────

    async def get_by_id(self, id: Any) -> T | None:
        """Fetch a single row by primary key."""
        async with self.session_factory() as session:
            return await session.get(self.model_class, id)

    async def find_one(self, **filters: Any) -> T | None:
        """Fetch first row matching all keyword filters."""
        async with self.session_factory() as session:
            stmt = select(self.model_class).filter_by(**filters).limit(1)
            result = await session.execute(stmt)
            return result.scalar_one_or_none()

    async def find_many(
        self,
        filters: dict[str, Any] | None = None,
        limit: int | None = None,
        order_by: str | None = None,
        descending: bool = False,
    ) -> list[T]:
        """Fetch rows matching filters with optional ordering and limit."""
        async with self.session_factory() as session:
            stmt = select(self.model_class)
            if filters:
                stmt = stmt.filter_by(**filters)
            if order_by:
                col = getattr(self.model_class, order_by, None)
                if col is not None:
                    stmt = stmt.order_by(col.desc() if descending else col)
            if limit:
                stmt = stmt.limit(limit)
            result = await session.execute(stmt)
            return list(result.scalars().all())

    async def exists(self, **filters: Any) -> bool:
        """Check if at least one row matches filters."""
        async with self.session_factory() as session:
            stmt = select(self.model_class).filter_by(**filters).limit(1)
            result = await session.execute(stmt)
            return result.scalar_one_or_none() is not None

    # ── Write ─────────────────────────────────────────────────────────────

    async def create(self, data: dict[str, Any]) -> T:
        """Insert a new row from a dict."""
        async with self.session_factory() as session:
            instance = self.model_class(**data)
            session.add(instance)
            await session.commit()
            await session.refresh(instance)
            return instance

    async def update(self, instance: T) -> T:
        """Persist changes made to an ORM instance."""
        async with self.session_factory() as session:
            session.add(instance)
            await session.commit()
            await session.refresh(instance)
            return instance

    async def delete(self, id: Any) -> bool:
        """Delete a row by primary key. Returns True if a row was deleted."""
        async with self.session_factory() as session:
            stmt = sa_delete(self.model_class).where(
                self.model_class.id == id  # type: ignore
            )
            result = await session.execute(stmt)
            await session.commit()
            return result.rowcount > 0
