import os
from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context
from app.core.config import settings
from app.models import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Alembic needs a sync driver URL (asyncpg:// → psycopg2://,
# aiosqlite:// → sqlite://). Pin psycopg2 explicitly: bare postgresql://
# makes SQLAlchemy pick the psycopg-v3 dialect, which the image (and
# requirements.txt) does not ship.
_sync_url = (
    settings.DATABASE_URL.replace("+asyncpg", "+psycopg2").replace("+aiosqlite", "")
)
config.set_main_option("sqlalchemy.url", _sync_url)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        # Out-of-band owner migrations backfill tenant tables whose FORCE RLS
        # is already armed; allow the migration session to see all campuses.
        # Never set in app runtime.
        if os.environ.get("MIGRATION_PLATFORM_BYPASS") == "1":
            connection.exec_driver_sql("SET app.current_platform = 'true'")
            # End SQLAlchemy 2's autobegin before Alembic opens its transaction.
            connection.commit()
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
