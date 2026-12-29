"""Integration tests for Alembic migrations and schema initialization hygiene."""

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlmodel import SQLModel

from app.services.database import DatabaseService

BACKEND_DIR = Path(__file__).resolve().parents[3]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"


def _alembic_config() -> Config:
    """Build an Alembic Config pointing at backend/alembic.ini."""
    return Config(str(ALEMBIC_INI))


@pytest.mark.integration
def test_single_alembic_head():
    """Migration history must maintain a single linear head."""
    script = ScriptDirectory.from_config(_alembic_config())
    heads = script.get_heads()
    assert len(heads) == 1, f"Expected 1 Alembic head, found {len(heads)}: {heads}"


@pytest.mark.integration
@pytest.mark.skipif(
    os.getenv("TEST_DATABASE_URL", "sqlite:///:memory:").startswith("sqlite"),
    reason="alembic check drift verification runs against PostgreSQL",
)
def test_alembic_check_zero_drift(test_engine):
    """Applied Alembic migrations must match SQLModel metadata with zero drift."""
    command.check(_alembic_config())


@pytest.mark.integration
@pytest.mark.skipif(
    os.getenv("TEST_DATABASE_URL", "sqlite:///:memory:").startswith("sqlite"),
    reason="adk PostgreSQL schema verification runs against PostgreSQL",
)
def test_adk_schema_exists_on_postgres(test_engine):
    """Alembic upgrade head must provision the dedicated ``adk`` Postgres schema."""
    with test_engine.connect() as conn:
        row = conn.execute(
            text("SELECT schema_name FROM information_schema.schemata WHERE schema_name = 'adk'")
        ).first()
    assert row is not None, "Expected Postgres schema 'adk' to exist after alembic upgrade head"


@pytest.mark.unit
def test_database_service_does_not_call_create_all(monkeypatch):
    """App startup must rely on Alembic rather than SQLModel.metadata.create_all."""
    monkeypatch.setenv("TEST_DATABASE_URL", "sqlite:///:memory:")
    service = DatabaseService()
    with patch.object(SQLModel.metadata, "create_all") as mock_create_all:
        _ = service.engine
        mock_create_all.assert_not_called()
    service.reset_engine()


@pytest.mark.unit
def test_database_service_honors_database_url(monkeypatch):
    """DatabaseService.get_connection_url must honor DATABASE_URL and prefer TEST_DATABASE_URL."""
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@localhost:5432/custom_db")
    service = DatabaseService()
    assert service.get_connection_url() == "postgresql+psycopg2://user:pass@localhost:5432/custom_db"

    monkeypatch.setenv("TEST_DATABASE_URL", "sqlite:///:memory:")
    assert service.get_connection_url() == "sqlite:///:memory:"


@pytest.mark.unit
def test_alembic_env_resolves_database_url_without_jwt_secret():
    """Alembic offline CLI must run with DATABASE_URL and APP_ENV=production without JWT_SECRET_KEY."""
    env = os.environ.copy()
    env.pop("JWT_SECRET_KEY", None)
    env.pop("TEST_DATABASE_URL", None)
    env["APP_ENV"] = "production"
    env["DATABASE_URL"] = "postgresql://user:pass@localhost:5432/rehearsed_ref"

    result = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "alembic", "-c", str(ALEMBIC_INI), "upgrade", "--sql", "head"],
        cwd=str(BACKEND_DIR.parent),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"alembic upgrade --sql failed:\nSTDOUT: {result.stdout}\nSTDERR: {result.stderr}"
    assert "CREATE TABLE" in result.stdout


@pytest.mark.unit
@pytest.mark.parametrize("env_name", ["staging", "production"])
def test_database_service_uses_cloud_sql_socket_and_configured_db(monkeypatch, env_name: str):
    """DatabaseService.get_connection_url must use /cloudsql and POSTGRES_DB in staging and production."""
    from app.core.config import Environment

    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    service = DatabaseService()

    with patch("app.services.database.base.settings") as mock_settings:
        mock_settings.ENVIRONMENT = Environment(env_name)
        mock_settings.POSTGRES_HOST = "proj:us-central1:inst"
        mock_settings.POSTGRES_PORT = 5432
        mock_settings.POSTGRES_DB = f"rehearsed_{env_name}"
        mock_settings.POSTGRES_USER = "postgres"
        mock_settings.POSTGRES_PASSWORD = "secret"

        parsed = make_url(service.get_connection_url())

    assert parsed.drivername == "postgresql+psycopg2"
    assert parsed.database == f"rehearsed_{env_name}"
    assert parsed.query["host"] == "/cloudsql/proj:us-central1:inst"


@pytest.mark.unit
def test_alembic_env_resolves_postgres_env_vars_without_jwt_secret():
    """Alembic offline CLI must resolve staging POSTGRES_* env vars without JWT_SECRET_KEY or DATABASE_URL."""
    env = os.environ.copy()
    env.pop("JWT_SECRET_KEY", None)
    env.pop("TEST_DATABASE_URL", None)
    env.pop("DATABASE_URL", None)
    env["APP_ENV"] = "staging"
    env["POSTGRES_HOST"] = "proj:us-central1:inst"
    env["POSTGRES_DB"] = "rehearsed_staging"
    env["POSTGRES_USER"] = "postgres"
    env["POSTGRES_PASSWORD"] = "secret"

    result = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "alembic", "-c", str(ALEMBIC_INI), "upgrade", "--sql", "head"],
        cwd=str(BACKEND_DIR.parent),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"alembic upgrade --sql failed:\nSTDOUT: {result.stdout}\nSTDERR: {result.stderr}"
    assert "CREATE TABLE" in result.stdout
    assert "TIMESTAMP WITH TIME ZONE" in result.stdout
