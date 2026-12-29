"""Unit tests for build_database_url and async pool configuration."""

import os
from unittest.mock import patch

import pytest
from sqlalchemy.engine import URL

from app.core.config import Environment, Settings
from app.services.database import DatabaseService, build_database_url


@pytest.mark.unit
class TestBuildDatabaseUrl:
    """Verify safe URL construction across environments and drivers."""

    def test_test_database_url_converts_postgres_drivers(self):
        with patch.dict(os.environ, {"TEST_DATABASE_URL": "postgresql://u:p@localhost:5432/db"}):
            assert build_database_url(async_driver=True) == "postgresql+asyncpg://u:p@localhost:5432/db"
            assert build_database_url(async_driver=False) == "postgresql+psycopg2://u:p@localhost:5432/db"
        with patch.dict(os.environ, {"TEST_DATABASE_URL": "postgresql+asyncpg://u:p@localhost:5432/db"}):
            assert build_database_url(async_driver=False) == "postgresql+psycopg2://u:p@localhost:5432/db"

    def test_test_database_url_converts_sqlite_to_aiosqlite(self):
        with patch.dict(os.environ, {"TEST_DATABASE_URL": "sqlite:///tmp/sample.db"}):
            assert build_database_url(async_driver=True) == "sqlite+aiosqlite:///tmp/sample.db"
            assert build_database_url(async_driver=False) == "sqlite:///tmp/sample.db"

    def test_production_cloud_sql_uses_configured_db_and_escapes_password(self):
        fake_settings = Settings()
        fake_settings.ENVIRONMENT = Environment.PRODUCTION
        fake_settings.POSTGRES_USER = "appuser"
        fake_settings.POSTGRES_PASSWORD = "p@ss/w:rd#1"
        fake_settings.POSTGRES_DB = "custom_prod_db"
        fake_settings.POSTGRES_HOST = "proj:region:instance"

        with (
            patch.dict(os.environ, {}, clear=False),
            patch("app.services.database.base.settings", fake_settings),
        ):
            os.environ.pop("TEST_DATABASE_URL", None)
            async_url = build_database_url(async_driver=True)
            assert isinstance(async_url, URL)
            assert async_url.drivername == "postgresql+asyncpg"
            assert async_url.database == "custom_prod_db"
            assert async_url.password == "p@ss/w:rd#1"
            assert async_url.query == {"host": "/cloudsql/proj:region:instance"}

            rendered = async_url.render_as_string(hide_password=False)
            assert "p%40ss%2Fw%3Ard%231" in rendered
            assert "custom_prod_db" in rendered

            sync_url = build_database_url(async_driver=False)
            assert isinstance(sync_url, URL)
            assert sync_url.drivername == "postgresql+psycopg2"

    def test_development_url_includes_host_and_port(self):
        fake_settings = Settings()
        fake_settings.ENVIRONMENT = Environment.DEVELOPMENT
        fake_settings.POSTGRES_USER = "dev"
        fake_settings.POSTGRES_PASSWORD = "secret"
        fake_settings.POSTGRES_DB = "rehearsed_dev"
        fake_settings.POSTGRES_HOST = "127.0.0.1"
        fake_settings.POSTGRES_PORT = 5433

        with (
            patch.dict(os.environ, {}, clear=False),
            patch("app.services.database.base.settings", fake_settings),
        ):
            os.environ.pop("TEST_DATABASE_URL", None)
            url = build_database_url(async_driver=True)
            assert isinstance(url, URL)
            assert url.drivername == "postgresql+asyncpg"
            assert url.host == "127.0.0.1"
            assert url.port == 5433
            assert url.database == "rehearsed_dev"

    def test_sync_url_converts_asyncpg_and_aiosqlite_and_postgres_scheme(self):
        with patch.dict(os.environ, {"TEST_DATABASE_URL": "postgresql+asyncpg://u:p@localhost:5432/db"}):
            assert build_database_url(async_driver=False) == "postgresql+psycopg2://u:p@localhost:5432/db"
            assert build_database_url(async_driver=True) == "postgresql+asyncpg://u:p@localhost:5432/db"

        with patch.dict(os.environ, {"TEST_DATABASE_URL": "sqlite+aiosqlite:///tmp/sample.db"}):
            assert build_database_url(async_driver=False) == "sqlite:///tmp/sample.db"
            assert build_database_url(async_driver=True) == "sqlite+aiosqlite:///tmp/sample.db"

        with patch.dict(os.environ, {"TEST_DATABASE_URL": "postgres://u:p@localhost:5432/db"}):
            assert build_database_url(async_driver=True) == "postgresql+asyncpg://u:p@localhost:5432/db"
            assert build_database_url(async_driver=False) == "postgresql+psycopg2://u:p@localhost:5432/db"

    def test_default_pool_budget_is_sized_for_multi_engine_cloud_run(self):
        with patch.dict(os.environ, {"APP_ENV": "test"}, clear=False):
            os.environ.pop("POSTGRES_POOL_SIZE", None)
            os.environ.pop("POSTGRES_MAX_OVERFLOW", None)
            os.environ.pop("POSTGRES_POOL_TIMEOUT", None)
            os.environ.pop("POSTGRES_POOL_RECYCLE", None)
            s = Settings()
            assert s.POSTGRES_POOL_SIZE == 5
            assert s.POSTGRES_MAX_OVERFLOW == 5
            assert s.POSTGRES_POOL_TIMEOUT == 30
            assert s.POSTGRES_POOL_RECYCLE == 1800
            assert isinstance(DatabaseService(), DatabaseService)
