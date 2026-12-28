"""Alembic migration environment configuration."""

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool
from sqlmodel import SQLModel

# Register all SQLModel table definitions on SQLModel.metadata.
import app.models.database  # noqa: F401

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = SQLModel.metadata

# LangGraph checkpoint tables are managed outside Alembic.
EXCLUDED_TABLES = frozenset(
    {
        "checkpoints",
        "checkpoint_blobs",
        "checkpoint_writes",
        "checkpoint_migrations",
    }
)


def include_object(object_, name, type_, reflected, compare_to):
    """Exclude externally managed tables and the ADK schema from Alembic diffs."""
    if getattr(object_, "schema", None) == "adk":
        return False
    return not (type_ == "table" and name in EXCLUDED_TABLES)


def _normalize_sync_url(raw_url: str) -> str:
    """Ensure Postgres URLs use the installed psycopg2 sync driver without importing app settings."""
    if raw_url.startswith("postgresql+asyncpg://"):
        return raw_url.replace("postgresql+asyncpg://", "postgresql+psycopg2://", 1)
    if raw_url.startswith("postgresql://"):
        return raw_url.replace("postgresql://", "postgresql+psycopg2://", 1)
    return raw_url


def get_database_url():
    """Resolve the sync database URL for migrations without eagerly loading app Settings."""
    override = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL")
    if override:
        return _normalize_sync_url(override)
    from app.services.database import build_database_url

    return build_database_url(async_driver=False)


def run_migrations_offline() -> None:
    """Run migrations in offline mode using SQL script output."""
    url = get_database_url()
    url_str = url.render_as_string(hide_password=False) if hasattr(url, "render_as_string") else str(url)
    context.configure(
        url=url_str,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_object=include_object,
        include_schemas=False,
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in online mode against a live database connection."""
    connectable = create_engine(get_database_url(), poolclass=pool.NullPool)

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=include_object,
            compare_type=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
