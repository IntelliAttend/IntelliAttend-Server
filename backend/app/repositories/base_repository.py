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
                ).scalar_or_none()
"""

import logging
from collections.abc import AsyncGenerator
from typing import TYPE_CHECKING, Any, Generic, TypeVar

from sqlalchemy import delete as sa_delete
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory

if TYPE_CHECKING:
    from app.core.authorization import AuthContext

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

    async def _session(self) -> AsyncGenerator[AsyncSession, None]:
        """Convenience: yield an async session (use with ``async with``)."""
        async with self.session_factory() as session:
            yield session

    # ── Read ──────────────────────────────────────────────────────────────

    async def get_by_id(self, id: Any) -> T | None:
        """Fetch a single row by primary key."""
        async with self.session_factory() as session:
            return await session.get(self.model_class, id)  # type: ignore[no-any-return]

    async def find_one(self, filters: dict[str, Any] | None = None, **filters_kw: Any) -> T | None:
        """Fetch first row matching all filters. Accepts dict or keyword args."""
        merged = {**(filters or {}), **filters_kw}
        async with self.session_factory() as session:
            stmt = select(self.model_class).filter_by(**merged).limit(1)
            result = await session.execute(stmt)
            return result.scalar_one_or_none()  # type: ignore[no-any-return]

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

    # ── Scoped Read (ABAC) ───────────────────────────────────────────────

    async def find_one_scoped(
        self, ctx: "AuthContext", **extra_filters: Any
    ) -> T | None:
        """Fetch first row matching scope + extra filters."""
        from app.core.authorization import ScopeBuilder

        async with self.session_factory() as session:
            stmt = select(self.model_class)
            stmt = ScopeBuilder.apply_to_query(stmt, ctx, self.model_class)
            if extra_filters:
                stmt = stmt.filter_by(**extra_filters)
            stmt = stmt.limit(1)
            result = await session.execute(stmt)
            return result.scalar_one_or_none()  # type: ignore[no-any-return]

    async def find_many_scoped(
        self,
        ctx: "AuthContext",  # noqa: F821
        extra_filters: dict[str, Any] | None = None,
        limit: int | None = None,
        order_by: str | None = None,
        descending: bool = False,
    ) -> list[T]:
        """Fetch rows matching scope + extra filters."""
        from app.core.authorization import ScopeBuilder

        async with self.session_factory() as session:
            stmt = select(self.model_class)
            stmt = ScopeBuilder.apply_to_query(stmt, ctx, self.model_class)
            if extra_filters:
                stmt = stmt.filter_by(**extra_filters)
            if order_by:
                col = getattr(self.model_class, order_by, None)
                if col is not None:
                    stmt = stmt.order_by(col.desc() if descending else col)
            if limit:
                stmt = stmt.limit(limit)
            result = await session.execute(stmt)
            return list(result.scalars().all())

    async def count_scoped(
        self,
        ctx: "AuthContext",  # noqa: F821
        extra_filters: dict[str, Any] | None = None,
    ) -> int:
        """Count rows matching scope + extra filters."""
        from sqlalchemy import func
        from sqlalchemy import select as sa_select

        from app.core.authorization import ScopeBuilder

        async with self.session_factory() as session:
            base_stmt = sa_select(self.model_class)
            base_stmt = ScopeBuilder.apply_to_query(base_stmt, ctx, self.model_class)
            if extra_filters:
                base_stmt = base_stmt.filter_by(**extra_filters)
            count_stmt = sa_select(func.count()).select_from(base_stmt.subquery())
            result = await session.execute(count_stmt)
            return result.scalar_one() or 0

    # ── Write ─────────────────────────────────────────────────────────────

    async def create(self, data: dict[str, Any]) -> T:
        """Insert a new row from a dict."""
        async with self.session_factory() as session:
            instance = self.model_class(**data)
            session.add(instance)
            await session.commit()
            await session.refresh(instance)
            return instance

    async def update(self, id_or_instance: Any, data: dict[str, Any] | None = None) -> T:
        """Persist changes. Accepts either (id, data_dict) or (instance)."""
        async with self.session_factory() as session:
            if data is not None:
                instance = await session.get(self.model_class, id_or_instance)
                if instance is None:
                    raise LookupError(
                        f"{self.model_class.__name__} with id={id_or_instance} not found"
                    )
                for key, value in data.items():
                    setattr(instance, key, value)
            else:
                instance = id_or_instance
            session.add(instance)
            await session.commit()
            await session.refresh(instance)
            return instance  # type: ignore[no-any-return]

    async def delete(self, id: Any) -> bool:
        """Delete a row by primary key. Returns True if a row was deleted."""
        async with self.session_factory() as session:
            stmt = sa_delete(self.model_class).where(
                self.model_class.id == id  # type: ignore
            )
            result = await session.execute(stmt)
            await session.commit()
            return result.rowcount > 0  # type: ignore[no-any-return]
