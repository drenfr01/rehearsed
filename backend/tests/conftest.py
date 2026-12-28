"""Shared pytest configuration and fixtures with SAVEPOINT async isolation."""

import os

# Must be set before any app imports so Settings() sees the test environment.
# PyJWT rejects empty HMAC keys (and warns on <32-byte HS256 keys), which happens in CI/fresh clones without .env.
os.environ["APP_ENV"] = "test"
os.environ["JWT_SECRET_KEY"] = os.environ.get("JWT_SECRET_KEY") or "test-only-jwt-secret-key-at-least-32-bytes"

import tempfile
import uuid
from collections.abc import AsyncGenerator, Generator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.main import app
from app.models.agent import Agent, AgentPersonality, AgentVoice
from app.models.agent_llm_config import AgentLlmConfig
from app.models.avatar import Avatar
from app.models.feedback import Feedback
from app.models.llm_model import LlmModel
from app.models.scenario import Scenario
from app.models.session import Session as ChatSession
from app.models.simulation import (
    InlineFeedbackRecord,
    SimulationSession,
    TurnIdempotency,
    WhiteboardHistory,
    WhiteboardState,
)
from app.models.user import User
from app.services.database import build_database_url, database_service


@pytest.fixture(autouse=True)
def disable_langfuse_tracing(monkeypatch):
    """Disable Langfuse tracing across tests."""
    monkeypatch.setenv("LANGFUSE_TRACING_ENABLED", "false")


def unique_email(prefix: str = "test") -> str:
    """Generate a unique email address for testing."""
    unique_id = str(uuid.uuid4()).replace("-", "")[:8]
    return f"{prefix}-{unique_id}@example.com"


def _cleanup_committed_tables(engine: Engine) -> None:
    """Wipe committed rows after sync fixtures (seed CLI and WebSocket tests)."""
    if engine.dialect.name == "postgresql":
        with engine.begin() as conn:
            conn.execute(
                text(
                    'TRUNCATE TABLE "whiteboard_history", "whiteboard_state", '
                    '"inline_feedback", "turn_idempotency", "simulation_session", '
                    '"agent_llm_config", "llm_model", "session", '
                    '"agent", "agent_voice", "agent_personality", "avatar", '
                    '"feedback", "scenario", "thread", "user" '
                    "RESTART IDENTITY CASCADE"
                )
            )
        return

    with Session(engine) as session:
        for model in (
            WhiteboardHistory,
            WhiteboardState,
            InlineFeedbackRecord,
            TurnIdempotency,
            SimulationSession,
            AgentLlmConfig,
            LlmModel,
            ChatSession,
            Agent,
            AgentVoice,
            AgentPersonality,
            Avatar,
            Feedback,
            Scenario,
            User,
        ):
            for record in session.exec(select(model)).all():
                session.delete(record)
        session.commit()


@pytest.fixture(scope="session")
def test_database_url() -> Generator[str]:
    """Provide a shared test DB URL (temp file on SQLite so sync/async/WS share state)."""
    configured = os.getenv("TEST_DATABASE_URL", "")
    if configured and configured != "sqlite:///:memory:":
        yield configured
        return

    with tempfile.TemporaryDirectory(prefix="rehearsed_pytest_") as tmpdir:
        url = f"sqlite:///{tmpdir}/test.db"
        prev = os.environ.get("TEST_DATABASE_URL")
        os.environ["TEST_DATABASE_URL"] = url
        try:
            yield url
        finally:
            if prev is None:
                os.environ.pop("TEST_DATABASE_URL", None)
            else:
                os.environ["TEST_DATABASE_URL"] = prev


@pytest.fixture(scope="session")
def test_engine(test_database_url: str) -> Generator[Engine]:
    """Create the session-scoped sync engine and run Alembic (Postgres) or DDL (SQLite)."""
    is_sqlite = test_database_url.startswith("sqlite")
    alembic_cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))

    engine_kwargs: dict[str, object] = {}
    if is_sqlite:
        engine_kwargs["connect_args"] = {"check_same_thread": False}

    engine = create_engine(test_database_url, **engine_kwargs)
    if is_sqlite:
        SQLModel.metadata.create_all(engine)
    else:
        command.upgrade(alembic_cfg, "head")

    database_service.engine = engine
    yield engine

    engine.dispose()
    if is_sqlite:
        SQLModel.metadata.drop_all(engine)
    else:
        command.downgrade(alembic_cfg, "base")


@pytest.fixture(scope="session")
def async_test_engine(test_engine: Engine, test_database_url: str) -> Generator[AsyncEngine]:
    """Create the session-scoped async engine (NullPool for event-loop safety)."""
    async_url = build_database_url(async_driver=True)
    is_sqlite = str(async_url).startswith("sqlite")
    kwargs: dict[str, object] = {"poolclass": NullPool}
    if is_sqlite:
        kwargs["connect_args"] = {"check_same_thread": False}

    engine = create_async_engine(async_url, **kwargs)
    if is_sqlite:

        @event.listens_for(engine.sync_engine, "connect")
        def _set_sqlite_isolation(dbapi_connection, _connection_record):
            dbapi_connection.isolation_level = None
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        @event.listens_for(engine.sync_engine, "begin")
        def _emit_sqlite_begin(conn):
            conn.exec_driver_sql("BEGIN")

    database_service.set_async_engine(engine)
    yield engine
    database_service.set_async_engine(None)


@pytest.fixture(autouse=True)
def reset_transitional_state() -> Generator[None]:
    """Clear test-connection bindings around every test."""
    yield
    database_service.bind_test_connection(None)


@pytest.fixture
def sync_db_session(test_engine: Engine, async_test_engine: AsyncEngine) -> Generator[Session]:
    """Sync SQLModel session for CLI seeding and TestClient WebSocket tests (cleans up via TRUNCATE/delete)."""
    database_service.bind_test_connection(None)
    database_service.engine = test_engine
    with Session(test_engine) as session:
        yield session
    _cleanup_committed_tables(test_engine)


@pytest.fixture
async def db_session(async_test_engine: AsyncEngine) -> AsyncGenerator[AsyncSession]:
    """Per-test AsyncSession wrapped in an outer transaction rolled back via SAVEPOINT."""
    async with async_test_engine.connect() as conn:
        trans = await conn.begin()
        database_service.bind_test_connection(conn)
        async with AsyncSession(
            bind=conn,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        ) as session:
            try:
                yield session
            finally:
                database_service.bind_test_connection(None)
                await trans.rollback()


@pytest.fixture
async def async_client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient]:
    """Async HTTP client sharing the active test's SAVEPOINT-isolated connection."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


@pytest.fixture
async def test_user(db_session: AsyncSession) -> User:
    """Create an approved non-admin test user."""
    user = User(
        email=unique_email("test"),
        hashed_password=User.hash_password("testpassword123"),
        is_approved=True,
        is_admin=False,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest.fixture
async def test_admin_user(db_session: AsyncSession) -> User:
    """Create an approved admin test user."""
    user = User(
        email=unique_email("admin"),
        hashed_password=User.hash_password("adminpassword123"),
        is_approved=True,
        is_admin=True,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest.fixture
async def test_unauthorized_user(db_session: AsyncSession) -> User:
    """Create an unapproved test user."""
    user = User(
        email=unique_email("unauthorized"),
        hashed_password=User.hash_password("testpassword123"),
        is_approved=False,
        is_admin=False,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest.fixture
def auth_token(test_chat_session: ChatSession) -> str:
    """Create a session JWT token for ``test_chat_session``."""
    from app.utils.auth import create_access_token

    token = create_access_token(str(test_chat_session.id), token_type="session")
    return token.access_token


@pytest.fixture
async def admin_token(test_admin_user: User, db_session: AsyncSession) -> str:
    """Create a session JWT token for ``test_admin_user``."""
    from app.utils.auth import create_access_token

    admin_session = ChatSession(id=str(uuid.uuid4()), user_id=test_admin_user.id, name="Admin Session")
    db_session.add(admin_session)
    await db_session.commit()
    await db_session.refresh(admin_session)

    token = create_access_token(str(admin_session.id), token_type="session")
    return token.access_token


@pytest.fixture
def authenticated_headers(auth_token: str) -> dict[str, str]:
    """Create authenticated request headers."""
    return {"Authorization": f"Bearer {auth_token}"}


@pytest.fixture
def admin_headers(admin_token: str) -> dict[str, str]:
    """Create authenticated request headers for admin user."""
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture
def mock_langfuse():
    """Mock Langfuse client."""
    with patch("app.main.langfuse") as mock:
        mock.capture = MagicMock()
        mock.score = MagicMock()
        yield mock


@pytest.fixture
def mock_google_cloud_text_to_speech():
    """Mock Google Cloud Text-to-Speech client."""
    with patch("app.services.gemini_text_to_speech.TextToSpeechClient") as mock:
        mock_instance = AsyncMock()
        mock.return_value = mock_instance
        mock_instance.synthesize_speech = AsyncMock(return_value=MagicMock(audio_content=b"fake audio"))
        yield mock_instance


@pytest.fixture
def mock_google_cloud_speech():
    """Mock Google Cloud Speech client."""
    with patch("app.services.speech_to_text.SpeechClient") as mock:
        mock_instance = AsyncMock()
        mock.return_value = mock_instance
        mock_instance.recognize = AsyncMock(return_value=MagicMock(results=[]))
        yield mock_instance


@pytest.fixture
def mock_langgraph_agent():
    """Mock LangGraphAgent instance methods."""
    from app.schemas.chat import ChatResponse, Message

    mock_agent = AsyncMock()
    mock_agent.llm = MagicMock()
    mock_agent.llm.model_name = "test-model"
    mock_agent.llm.model = "test-model"

    mock_agent.get_response = AsyncMock(
        return_value=ChatResponse(messages=[Message(role="assistant", content="Test response")])
    )
    mock_agent.get_resumption_response = AsyncMock(
        return_value=ChatResponse(messages=[Message(role="assistant", content="Test resumption response")])
    )

    async def mock_stream():
        yield "Test "
        yield "stream "
        yield "response"

    mock_agent.get_stream_response = mock_stream
    mock_agent.get_chat_history = AsyncMock(
        return_value=[
            Message(role="user", content="Test message"),
            Message(role="assistant", content="Test response"),
        ]
    )
    mock_agent.clear_chat_history = AsyncMock(return_value=None)

    with patch("app.api.v1.chatbot.agent", mock_agent):
        yield mock_agent


@pytest.fixture
def mock_speech_to_text_service():
    """Mock SpeechToTextService instance."""
    mock_service = AsyncMock()
    mock_service.transcribe_audio = AsyncMock(return_value="transcribed text")

    with patch("app.api.v1.chatbot.speech_to_text_service", mock_service):
        yield mock_service


@pytest.fixture
def mock_text_to_speech_service():
    """Mock GeminiTextToSpeech instance."""
    mock_service = MagicMock()
    mock_service.synthesize = MagicMock(return_value=b"fake audio bytes")
    mock_service.synthesize_async = AsyncMock(return_value=b"fake audio bytes")

    with patch("app.api.v1.deps.text_to_speech_service", mock_service):
        with patch("app.api.v1.deps.get_text_to_speech_service", return_value=mock_service):
            yield mock_service


@pytest.fixture
async def test_scenario(db_session: AsyncSession) -> Scenario:
    """Create a global test scenario."""
    scenario = Scenario(
        name="Test Scenario",
        description="Test scenario description",
        overview="Test overview",
        system_instructions="Test system instructions",
        initial_prompt="Test initial prompt",
        teaching_objectives="Test teaching objectives",
    )
    db_session.add(scenario)
    await db_session.commit()
    await db_session.refresh(scenario)
    return scenario


@pytest.fixture
async def test_agent_personality(db_session: AsyncSession) -> AgentPersonality:
    """Create a global test agent personality."""
    personality = AgentPersonality(
        name="Test Personality",
        personality_description="Test personality description",
    )
    db_session.add(personality)
    await db_session.commit()
    await db_session.refresh(personality)
    return personality


@pytest.fixture
async def test_agent(
    db_session: AsyncSession,
    test_scenario: Scenario,
    test_agent_personality: AgentPersonality,
) -> Agent:
    """Create a global test agent."""
    agent = Agent(
        id=str(uuid.uuid4()),
        name="Test Agent",
        scenario_id=test_scenario.id,
        agent_personality_id=test_agent_personality.id,
        objective="Test objective",
        instructions="Test instructions",
        constraints="Test constraints",
        context="Test context",
    )
    db_session.add(agent)
    await db_session.commit()
    await db_session.refresh(agent)
    return agent


@pytest.fixture
async def test_chat_session(db_session: AsyncSession, test_user: User) -> ChatSession:
    """Create a test chat session."""
    session = ChatSession(id=str(uuid.uuid4()), user_id=test_user.id, name="Test Session")
    db_session.add(session)
    await db_session.commit()
    await db_session.refresh(session)
    return session


@pytest.fixture(autouse=True)
def reset_settings():
    """Reset APP_ENV to test before each test."""
    original_env = os.environ.get("APP_ENV")
    os.environ["APP_ENV"] = "test"
    yield
    if original_env:
        os.environ["APP_ENV"] = original_env
    elif "APP_ENV" in os.environ:
        del os.environ["APP_ENV"]
