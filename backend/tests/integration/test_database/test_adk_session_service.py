"""Postgres integration tests verifying ADK session tables isolate into schema ``adk``."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.core.adk.session_service import create_adk_session_service


@pytest.mark.integration
async def test_adk_session_service_uses_adk_schema_on_postgres(test_engine: Engine):
    """Verify ``DatabaseSessionService`` stores sessions in ``adk`` without polluting ``public``."""
    if test_engine.dialect.name != "postgresql":
        pytest.skip("ADK schema isolation test requires PostgreSQL")

    session_service, adk_engine = create_adk_session_service()
    assert adk_engine is not None
    session_id = f"pg-adk-{uuid.uuid4()}"
    try:
        created = await session_service.create_session(
            app_name="rehearsed_classroom",
            user_id="test-user-1",
            session_id=session_id,
        )
        assert created.id == session_id

        fetched = await session_service.get_session(
            app_name="rehearsed_classroom",
            user_id="test-user-1",
            session_id=session_id,
        )
        assert fetched is not None
        assert fetched.id == session_id

        await session_service.delete_session(
            app_name="rehearsed_classroom",
            user_id="test-user-1",
            session_id=session_id,
        )

        with test_engine.connect() as conn:
            adk_tables = {
                row[0]
                for row in conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'adk'")).fetchall()
            }
            public_tables = {
                row[0]
                for row in conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")).fetchall()
            }
        assert "sessions" in adk_tables
        assert "events" in adk_tables
        assert "sessions" not in public_tables
        assert "events" not in public_tables
    finally:
        await adk_engine.dispose()
