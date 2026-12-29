"""Unit tests for shared PostgreSQL URL construction helpers."""

import pytest
from psycopg.conninfo import conninfo_to_dict
from sqlalchemy.engine import make_url

from app.core.database_url import (
    PostgresConnectionConfig,
    build_postgres_url,
    resolve_database_url_from_env,
)


@pytest.mark.unit
class TestBuildPostgresUrl:
    """Test build_postgres_url across TCP, Cloud SQL, and password escaping cases."""

    def test_development_tcp_urls(self):
        config = PostgresConnectionConfig(
            host="localhost",
            port=5432,
            database="rehearsed_dev",
            user="postgres",
            password="secret",
            environment="development",
        )

        sa_url = make_url(build_postgres_url(config, drivername="postgresql+psycopg2"))
        assert sa_url.drivername == "postgresql+psycopg2"
        assert sa_url.host == "localhost"
        assert sa_url.port == 5432
        assert sa_url.database == "rehearsed_dev"
        assert sa_url.username == "postgres"
        assert sa_url.password == "secret"

        libpq_url = build_postgres_url(config, drivername="postgresql")
        assert libpq_url.startswith("postgresql://")
        assert conninfo_to_dict(libpq_url)["dbname"] == "rehearsed_dev"

    def test_staging_uses_cloud_sql_socket_and_configured_db(self):
        config = PostgresConnectionConfig(
            host="proj:us-central1:inst",
            port=5432,
            database="rehearsed_staging",
            user="postgres",
            password="secret",
            environment="staging",
        )

        sa_url = make_url(build_postgres_url(config))
        assert sa_url.drivername == "postgresql+psycopg2"
        assert sa_url.database == "rehearsed_staging"
        assert sa_url.query["host"] == "/cloudsql/proj:us-central1:inst"
        assert sa_url.host is None

    def test_production_uses_configured_db_not_hardcoded_name(self):
        config = PostgresConnectionConfig(
            host="proj:us-central1:prod-sql",
            port=5432,
            database="custom_prod_db",
            user="appuser",
            password="secret",
            environment="production",
        )

        sa_url = make_url(build_postgres_url(config))
        assert sa_url.database == "custom_prod_db"
        assert sa_url.query["host"] == "/cloudsql/proj:us-central1:prod-sql"

    def test_already_prefixed_cloud_sql_host_not_double_prefixed(self):
        config = PostgresConnectionConfig(
            host="/cloudsql/proj:us-central1:inst",
            port=5432,
            database="rehearsed",
            user="postgres",
            password="secret",
            environment="production",
        )

        sa_url = make_url(build_postgres_url(config))
        assert sa_url.query["host"] == "/cloudsql/proj:us-central1:inst"

    def test_special_characters_in_password_round_trip(self):
        raw_password = "p@ss/word:1#?"
        config = PostgresConnectionConfig(
            host="proj:us-central1:inst",
            port=5432,
            database="rehearsed_staging",
            user="postgres",
            password=raw_password,
            environment="staging",
        )

        sa_str = build_postgres_url(config, drivername="postgresql+psycopg2")
        assert make_url(sa_str).password == raw_password

        libpq_str = build_postgres_url(config, drivername="postgresql")
        assert conninfo_to_dict(libpq_str)["password"] == raw_password


@pytest.mark.unit
class TestResolveDatabaseUrlFromEnv:
    """Test env var precedence and Cloud SQL resolution without importing Settings."""

    def test_precedence_test_db_over_database_url_over_postgres_vars(self, monkeypatch):
        monkeypatch.setenv("POSTGRES_HOST", "proj:us-central1:inst")
        monkeypatch.setenv("POSTGRES_DB", "rehearsed_staging")
        monkeypatch.setenv("APP_ENV", "staging")
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("TEST_DATABASE_URL", raising=False)

        resolved_pg = make_url(resolve_database_url_from_env())
        assert resolved_pg.query["host"] == "/cloudsql/proj:us-central1:inst"
        assert resolved_pg.database == "rehearsed_staging"

        monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@localhost:5432/from_database_url")
        assert resolve_database_url_from_env() == "postgresql://user:pass@localhost:5432/from_database_url"

        monkeypatch.setenv("TEST_DATABASE_URL", "sqlite:///:memory:")
        assert resolve_database_url_from_env() == "sqlite:///:memory:"
