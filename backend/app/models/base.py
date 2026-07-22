from sqlalchemy.orm import DeclarativeBase

from app.core.database import metadata


class Base(DeclarativeBase):
    metadata = metadata
