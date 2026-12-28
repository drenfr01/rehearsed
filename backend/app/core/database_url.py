"""Shared PostgreSQL connection URL builders with Cloud SQL socket support.

This module intentionally avoids importing ``app.core.config`` or
``app.core.logging`` so Alembic migrations can resolve database URLs without
triggering full application settings validation or log directory creation.
"""

import os
from dataclasses import dataclass

from sqlalchemy.engine import URL

CLOUD_SQL_ENVS: frozenset[str] = frozenset({"staging", "stage", "production", "prod"})
DEFAULT_POSTGRES_PORT = 5432


@dataclass(frozen=True, slots=True)
class PostgresConnectionConfig:
    """Typed PostgreSQL connection parameters."""

    host: str
    port: int
    database: str
    user: str
    password: str
    environment: str


def is_cloud_sql_host(host: str, environment: str) -> bool:
    """Return True when the connection should use a Cloud SQL Unix socket."""
    return host.startswith("/cloudsql/") or host.count(":") == 2 or environment.lower() in CLOUD_SQL_ENVS


def format_cloud_sql_socket_dir(host: str) -> str:
    """Return the normalized ``/cloudsql/<instance>`` socket directory path."""
    if host.startswith("/cloudsql/"):
        return host
    return f"/cloudsql/{host}"


def build_postgres_url(
    config: PostgresConnectionConfig,
    *,
    drivername: str = "postgresql+psycopg2",
) -> str:
    """Build a properly escaped PostgreSQL URL for TCP or Cloud SQL sockets."""
    if is_cloud_sql_host(config.host, config.environment):
        url = URL.create(
            drivername=drivername,
            username=config.user,
            password=config.password,
            database=config.database,
            query={"host": format_cloud_sql_socket_dir(config.host)},
        )
    else:
        url = URL.create(
            drivername=drivername,
            username=config.user,
            password=config.password,
            host=config.host,
            port=config.port,
            database=config.database,
        )
    return url.render_as_string(hide_password=False)


def resolve_database_url_from_env(*, drivername: str = "postgresql+psycopg2") -> str:
    """Resolve a database URL from env vars without loading app Settings."""
    env_url = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL")
    if env_url:
        return env_url

    config = PostgresConnectionConfig(
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=int(os.getenv("POSTGRES_PORT", str(DEFAULT_POSTGRES_PORT))),
        database=os.getenv("POSTGRES_DB", "rehearsed"),
        user=os.getenv("POSTGRES_USER", "postgres"),
        password=os.getenv("POSTGRES_PASSWORD", "postgres"),
        environment=os.getenv("APP_ENV", "development"),
    )
    return build_postgres_url(config, drivername=drivername)
