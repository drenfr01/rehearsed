"""Unit tests covering FastAPI lifespan, health check, and error handlers in ``app.main``."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.v1.deps import get_simulation_session_service
from app.core.config import Environment, settings
from app.main import (
    _close_genai_client,
    _handle_rate_limit_exceeded,
    _init_lifespan_clients,
    app,
    lifespan,
)
from app.services.simulation_session_service import SimulationSessionService


@pytest.mark.asyncio
class TestMainEndpointsAndHandlers:
    """Verify root, health, validation error, and rate limit handlers."""

    async def test_root_endpoint_returns_metadata(self):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/")
        assert response.status_code == 200
        body = response.json()
        assert body["name"] == settings.PROJECT_NAME
        assert body["status"] == "healthy"
        assert body["swagger_url"] == "/docs"

    async def test_health_returns_200_when_database_healthy(self):
        with patch("app.main.database_service.health_check", new=AsyncMock(return_value=True)):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                response = await client.get("/health")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "healthy"
        assert body["components"]["database"] == "healthy"

    async def test_health_returns_503_when_database_unhealthy(self):
        with patch("app.main.database_service.health_check", new=AsyncMock(return_value=False)):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                response = await client.get("/health")
        assert response.status_code == 503
        body = response.json()
        assert body["status"] == "degraded"
        assert body["components"]["database"] == "unhealthy"

    async def test_rate_limit_handler_reraises_unrelated_exceptions(self):
        fake_request = MagicMock()
        with pytest.raises(RuntimeError, match="boom"):
            await _handle_rate_limit_exceeded(fake_request, RuntimeError("boom"))


@pytest.mark.asyncio
class TestMainLifespanHelpers:
    """Verify lifespan client initialization, cleanup, and shutdown orchestration."""

    async def test_close_genai_client_handles_none_and_closes_sync_and_async(self):
        await _close_genai_client(None)

        aio_close = AsyncMock()
        sync_close = MagicMock()
        client = SimpleNamespace(aio=SimpleNamespace(aclose=aio_close), close=sync_close)
        await _close_genai_client(client)

        aio_close.assert_awaited_once()
        sync_close.assert_called_once()

    async def test_init_lifespan_clients_skips_in_test_environment(self):
        test_app = FastAPI()
        with patch.object(settings, "ENVIRONMENT", Environment.TEST):
            engine = await _init_lifespan_clients(test_app)
        assert engine is None
        assert test_app.state.adk_session_service is None
        assert test_app.state.adk_engine is None
        assert test_app.state.genai_client is None

    async def test_init_lifespan_clients_initializes_adk_and_genai_in_non_test(self):
        from app.core.config import GeminiLiveBackend

        test_app = FastAPI()
        fake_session_service = MagicMock()
        fake_engine = MagicMock()
        fake_genai = MagicMock()
        fake_vertex_live = MagicMock()
        fake_ai_studio_live = MagicMock()

        def _fake_build_live(*, backend=None, **_kwargs):
            return fake_vertex_live if backend == GeminiLiveBackend.VERTEXAI else fake_ai_studio_live

        with (
            patch.object(settings, "ENVIRONMENT", Environment.DEVELOPMENT),
            patch.object(settings, "ALLOW_ADK_ORCHESTRATOR", True),
            patch.object(settings, "GOOGLE_CLOUD_PROJECT", "demo-project"),
            patch.object(settings, "GEMINI_LIVE_API_KEY", "live-test-key"),
            patch("app.main.create_adk_session_service", return_value=(fake_session_service, fake_engine)),
            patch("app.main.build_vertex_client", return_value=fake_genai),
            patch("app.main.build_live_client", side_effect=_fake_build_live),
        ):
            engine = await _init_lifespan_clients(test_app)

        assert engine is fake_engine
        assert test_app.state.adk_session_service is fake_session_service
        assert test_app.state.adk_engine is fake_engine
        assert test_app.state.genai_client is fake_genai
        assert test_app.state.live_genai_clients == {
            GeminiLiveBackend.VERTEXAI: fake_vertex_live,
            GeminiLiveBackend.AI_STUDIO: fake_ai_studio_live,
        }

    async def test_lifespan_runs_startup_and_clean_shutdown(self):
        test_app = FastAPI()
        fake_engine = MagicMock()
        fake_engine.dispose = AsyncMock()
        fake_genai = SimpleNamespace(aio=SimpleNamespace(aclose=AsyncMock()), close=MagicMock())
        fake_tts_genai = SimpleNamespace(aio=SimpleNamespace(aclose=AsyncMock()), close=MagicMock())
        fake_artifact = MagicMock()

        async def _fake_init(a: FastAPI):
            a.state.genai_client = fake_genai
            a.state.tts_genai_client = fake_tts_genai
            return fake_engine

        with (
            patch.object(settings, "ENVIRONMENT", Environment.DEVELOPMENT),
            patch.object(settings, "GOOGLE_CLOUD_PROJECT", "demo-project"),
            patch.object(settings, "LANGFUSE_PUBLIC_KEY", "pk-test"),
            patch.object(settings, "LANGFUSE_SECRET_KEY", "sk-test"),
            patch("app.main.create_artifact_service", return_value=fake_artifact),
            patch("app.main.setup_adk_telemetry") as mock_telemetry,
            patch("app.main._init_lifespan_clients", new=_fake_init),
            patch("app.main.background_task_registry.drain", new=AsyncMock()) as mock_drain,
            patch("app.main.database_service.dispose_async", new=AsyncMock()) as mock_db_dispose,
            patch("app.main.langfuse") as mock_langfuse,
        ):
            async with lifespan(test_app):
                assert test_app.state.artifact_service is fake_artifact
                mock_telemetry.assert_called_once()

        mock_drain.assert_awaited_once()
        fake_tts_genai.aio.aclose.assert_awaited_once()
        fake_tts_genai.close.assert_called_once()
        fake_genai.aio.aclose.assert_awaited_once()
        fake_genai.close.assert_called_once()
        fake_engine.dispose.assert_awaited_once()
        mock_db_dispose.assert_awaited_once()
        mock_langfuse.flush.assert_called_once()
        mock_langfuse.shutdown.assert_called_once()


@pytest.mark.asyncio
class TestUnitOfWorkCommitOrdering:
    """Verify request-scoped DB transactions commit before HTTP response bytes are sent."""

    async def test_get_uow_commits_before_http_response_start(self):
        """FastAPI must commit ``get_db_session`` before sending ``http.response.start``."""
        events: list[str] = []

        fake_session = MagicMock()

        async def _commit() -> None:
            events.append("db_commit")

        fake_session.commit = AsyncMock(side_effect=_commit)
        fake_session.rollback = AsyncMock()

        @asynccontextmanager
        async def _fake_session_ctx():
            yield fake_session

        probe_app = FastAPI()

        @probe_app.delete("/probe")
        async def _probe(service: SimulationSessionService = Depends(get_simulation_session_service)):
            assert service is not None
            events.append("route_body")
            return {"ok": True}

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "DELETE",
            "scheme": "http",
            "path": "/probe",
            "raw_path": b"/probe",
            "query_string": b"",
            "headers": [],
            "server": ("127.0.0.1", 8001),
            "client": ("127.0.0.1", 12345),
        }

        async def _receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def _send(message):
            events.append(f"asgi:{message['type']}")

        with patch("app.api.v1.deps.database_service.session", new=_fake_session_ctx):
            await probe_app(scope, _receive, _send)

        assert "db_commit" in events
        assert "asgi:http.response.start" in events
        assert events.index("db_commit") < events.index("asgi:http.response.start")
