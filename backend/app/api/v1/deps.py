"""Dependencies for API endpoints.

This module provides dependency injection functions for request-scoped
database sessions, Units of Work, shared services, ownership checks, and
short-lived auth resolution across API routes.
"""

from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

from fastapi import Depends, HTTPException, Request, WebSocket
from fastapi.requests import HTTPConnection
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from google import genai
from google.adk.artifacts import BaseArtifactService, GcsArtifactService, InMemoryArtifactService
from google.adk.sessions import BaseSessionService, InMemorySessionService
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.adk.live_orchestrator import ADKLiveOrchestrator
from app.core.adk.orchestrator import ADKClassroomOrchestrator, ADKOrchestratorDeps
from app.core.adk.summary_feedback import generate_adk_summary_feedback
from app.core.config import Environment, settings
from app.core.logging import logger
from app.core.protocols import ClassroomOrchestrator, TextToSpeech, VoiceDesigner
from app.core.whiteboard.sketch_compiler import GeminiSketchCompiler, WhiteboardSketchCompiler
from app.models.scenario import Scenario
from app.models.session import Session
from app.models.user import User
from app.schemas.feedback import SummaryFeedbackResponse
from app.services.content_service import ContentService
from app.services.database import UnitOfWork, database_service
from app.services.database.base import DatabaseService
from app.services.database.session import SessionRepository
from app.services.database.user import UserRepository
from app.services.gemini_text_to_speech import GeminiTextToSpeech
from app.services.simulation_session_service import SimulationSessionService
from app.services.voice_design import GeminiVoiceDesignService
from app.utils.auth import TokenType, verify_token, verify_token_any_type
from app.utils.sanitization import sanitize_string

SummaryFeedbackGenerator = Callable[..., Awaitable[SummaryFeedbackResponse | str]]

# Create singleton instances
text_to_speech_service = GeminiTextToSpeech()
voice_designer_service = GeminiVoiceDesignService()
bearer_security = HTTPBearer()
optional_bearer_security = HTTPBearer(auto_error=False)


@dataclass(frozen=True, slots=True)
class AuthContext:
    """Resolved authentication identity preserving the session ID when present."""

    user: User
    session_id: str | None = None


class _OwnedResource(Protocol):
    """Protocol for resources that may be global (owner_id=None) or user-owned."""

    owner_id: int | None


def unauthorized_exception() -> HTTPException:
    """Return a uniform 401 HTTPException for authentication failures."""
    return HTTPException(
        status_code=401,
        detail="Invalid authentication credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


def can_access_owned_resource(owner_id: int | None, user_id: int | None) -> bool:
    """Return True if a global or user-owned resource is accessible to *user_id*."""
    return owner_id is None or (user_id is not None and owner_id == user_id)


def can_access_scenario(scenario: Scenario, user_id: int | None) -> bool:
    """Return True if *scenario* is accessible to *user_id*."""
    return can_access_owned_resource(scenario.owner_id, user_id)


def assert_owned_resource_access[T: _OwnedResource](
    resource: T | None,
    user_id: int | None,
    resource_name: str = "Resource",
) -> T:
    """Ensure an owned resource exists and is accessible to the caller."""
    if resource is None:
        raise HTTPException(status_code=404, detail=f"{resource_name} not found")
    if not can_access_owned_resource(resource.owner_id, user_id):
        raise HTTPException(status_code=403, detail=f"Access denied to this {resource_name.lower()}")
    return resource


def assert_scenario_access(scenario: Scenario | None, user_id: int | None) -> Scenario:
    """Ensure a scenario exists and is accessible to the caller.

    Global scenarios (``owner_id is None``) are accessible to all callers.
    User-local scenarios are accessible only to their owner.
    """
    return assert_owned_resource_access(scenario, user_id, "Scenario")


async def get_db_session() -> AsyncGenerator[AsyncSession]:
    """Yield a request-scoped AsyncSession committing on success and rolling back on error."""
    async with database_service.session() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def get_uow(session: AsyncSession = Depends(get_db_session, scope="function")) -> UnitOfWork:
    """Provide a request-scoped UnitOfWork that commits before HTTP response bytes are sent."""
    return UnitOfWork(session)


def get_content_service(uow: UnitOfWork = Depends(get_uow)) -> ContentService:
    """Provide a request-scoped ContentService bound to the active UnitOfWork."""
    return ContentService(uow)


def get_simulation_session_service(uow: UnitOfWork = Depends(get_uow)) -> SimulationSessionService:
    """Provide a request-scoped SimulationSessionService bound to the active UnitOfWork."""
    return SimulationSessionService(uow)


def get_database_service() -> DatabaseService:
    """Get the singleton database service instance (used by WebSockets, slow routes, and health checks)."""
    return database_service


def get_text_to_speech_service(request: Request) -> TextToSpeech:
    """Return the lifespan-managed text-to-speech service or module fallback."""
    service: TextToSpeech | None = getattr(request.app.state, "tts_service", None)
    return service if service is not None else text_to_speech_service


def get_voice_designer_service(request: Request) -> VoiceDesigner:
    """Return the lifespan-managed voice design service or module fallback."""
    service: VoiceDesigner | None = getattr(request.app.state, "voice_designer_service", None)
    return service if service is not None else voice_designer_service


def create_artifact_service() -> BaseArtifactService:
    """Construct the ADK artifact service for the active environment."""
    if settings.GCS_ARTIFACTS_BUCKET and settings.ENVIRONMENT != Environment.TEST:
        return GcsArtifactService(bucket_name=settings.GCS_ARTIFACTS_BUCKET)
    return InMemoryArtifactService()


def get_artifact_service(connection: HTTPConnection) -> BaseArtifactService:
    """Return the lifespan-managed ADK artifact service stored on ``app.state``."""
    service = getattr(connection.app.state, "artifact_service", None)
    if service is None:
        service = create_artifact_service()
        connection.app.state.artifact_service = service
    return service


def _get_adk_session_service(app_state: Any) -> BaseSessionService:
    """Return the lifespan-managed ADK session service across HTTP and WebSocket routes."""
    session_service: BaseSessionService | None = getattr(app_state, "adk_session_service", None)
    if session_service is None:
        if settings.ENVIRONMENT == Environment.TEST:
            session_service = InMemorySessionService()
            app_state.adk_session_service = session_service
        else:
            raise HTTPException(status_code=503, detail="ADK session service is not initialized")
    return session_service


def get_classroom_orchestrator(
    request: Request,
    db: DatabaseService = Depends(get_database_service),
) -> ClassroomOrchestrator:
    """Provide an ADK classroom orchestrator wired strictly from lifespan ``app.state`` singletons."""
    session_service = _get_adk_session_service(request.app.state)
    deps = ADKOrchestratorDeps(
        database_service=db,
        session_service=session_service,
        genai_client=getattr(request.app.state, "genai_client", None),
    )
    return ADKClassroomOrchestrator(deps)


def get_sketch_compiler(connection: HTTPConnection) -> WhiteboardSketchCompiler | None:
    """Return a stateless ``GeminiSketchCompiler`` backed by the lifespan Vertex client."""
    client: genai.Client | None = getattr(connection.app.state, "genai_client", None)
    if client is None:
        return None
    return GeminiSketchCompiler(client=client)


def get_live_orchestrator(
    websocket: WebSocket,
    db: DatabaseService = Depends(get_database_service),
    sketch_compiler: WhiteboardSketchCompiler | None = Depends(get_sketch_compiler),
) -> ADKLiveOrchestrator:
    """Provide an ADK Live orchestrator sharing lifespan-managed session, DB, and GenAI singletons."""
    session_service = _get_adk_session_service(websocket.app.state)
    live_clients = getattr(websocket.app.state, "live_genai_clients", None)
    return ADKLiveOrchestrator(
        session_service=session_service,
        database_service=db,
        live_clients=live_clients,
        sketch_compiler=sketch_compiler,
    )


@dataclass(frozen=True, slots=True)
class TurnExecutionDeps:
    """Bundled boundary dependencies required by ``POST /sessions/{run_id}/turn``."""

    database_service: DatabaseService
    orchestrator: ClassroomOrchestrator
    tts_service: TextToSpeech
    artifact_service: BaseArtifactService
    sketch_compiler: WhiteboardSketchCompiler | None = None


def get_turn_execution_deps(
    db: DatabaseService = Depends(get_database_service),
    orchestrator: ClassroomOrchestrator = Depends(get_classroom_orchestrator),
    tts_service: TextToSpeech = Depends(get_text_to_speech_service),
    artifact_service: BaseArtifactService = Depends(get_artifact_service),
    sketch_compiler: WhiteboardSketchCompiler | None = Depends(get_sketch_compiler),
) -> TurnExecutionDeps:
    """Provide bundled database, orchestrator, TTS, artifact, and sketch dependencies for turn streaming."""
    return TurnExecutionDeps(
        database_service=db,
        orchestrator=orchestrator,
        tts_service=tts_service,
        artifact_service=artifact_service,
        sketch_compiler=sketch_compiler,
    )


def get_genai_client(request: Request) -> genai.Client | None:
    """Return the lifespan-managed ``google.genai.Client`` stored on ``app.state``."""
    return getattr(request.app.state, "genai_client", None)


def get_summary_feedback_generator() -> SummaryFeedbackGenerator:
    """Provide the server-side ADK summary feedback generator function."""
    return generate_adk_summary_feedback


@dataclass(frozen=True, slots=True)
class SummaryFeedbackDeps:
    """Bundled boundary dependencies required by ``POST /sessions/{run_id}/summary-feedback``."""

    database_service: DatabaseService
    orchestrator: ClassroomOrchestrator
    summary_generator: SummaryFeedbackGenerator
    genai_client: genai.Client | None


def get_summary_feedback_deps(
    db: DatabaseService = Depends(get_database_service),
    orchestrator: ClassroomOrchestrator = Depends(get_classroom_orchestrator),
    summary_generator: SummaryFeedbackGenerator = Depends(get_summary_feedback_generator),
    genai_client: genai.Client | None = Depends(get_genai_client),
) -> SummaryFeedbackDeps:
    """Provide bundled dependencies for server-side session summary feedback generation."""
    return SummaryFeedbackDeps(
        database_service=db,
        orchestrator=orchestrator,
        summary_generator=summary_generator,
        genai_client=genai_client,
    )


async def _lookup_auth_context_for_claim(db: DatabaseService, subject: str, token_type: str) -> AuthContext | None:
    """Look up an AuthContext from a verified JWT claim inside a short-lived read session."""
    async with db.session() as db_session:
        if token_type == TokenType.SESSION:
            session_id = sanitize_string(subject)
            chat_session = await SessionRepository(db_session).get_session(session_id)
            if chat_session is None:
                return None
            user = await UserRepository(db_session).get_user(chat_session.user_id)
            return AuthContext(user=user, session_id=session_id) if user is not None else None
        if token_type == TokenType.USER:
            user = await UserRepository(db_session).get_user(int(subject))
            return AuthContext(user=user, session_id=None) if user is not None else None
    return None


async def resolve_auth_context_from_token(db: DatabaseService, raw_token: str) -> AuthContext | None:
    """Verify any supported JWT and resolve its AuthContext, returning None for invalid tokens."""
    try:
        token = sanitize_string(raw_token)
        result = verify_token_any_type(token)
        if result is None:
            logger.warning("invalid_token")
            return None
        subject, token_type = result
        return await _lookup_auth_context_for_claim(db, subject, token_type)
    except (ValueError, TypeError) as err:
        logger.warning("token_validation_failed", error=str(err))
        return None


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_security),
    db: DatabaseService = Depends(get_database_service),
) -> User:
    """Resolve the current User from a user-type JWT in a short-lived session."""
    try:
        token = sanitize_string(credentials.credentials)
        user_id = verify_token(token, expected_type=TokenType.USER)
        if user_id is None:
            logger.warning("invalid_token")
            raise unauthorized_exception()
        user_id_int = int(user_id)
    except (ValueError, TypeError) as err:
        logger.warning("token_validation_failed", error=str(err))
        raise unauthorized_exception() from err

    async with db.session() as db_session:
        user = await UserRepository(db_session).get_user(user_id_int)
    if user is None:
        logger.warning("user_not_found", user_id=user_id_int)
        raise unauthorized_exception()
    return user


async def get_current_session(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_security),
    db: DatabaseService = Depends(get_database_service),
) -> Session:
    """Resolve the current Session from a session-type JWT in a short-lived session."""
    try:
        token = sanitize_string(credentials.credentials)
        session_id = verify_token(token, expected_type=TokenType.SESSION)
        if session_id is None:
            logger.warning("session_id_not_found")
            raise unauthorized_exception()
        session_id = sanitize_string(session_id)
    except (ValueError, TypeError) as err:
        logger.warning("token_validation_failed", error=str(err))
        raise unauthorized_exception() from err

    async with db.session() as db_session:
        session = await SessionRepository(db_session).get_session(session_id)
    if session is None:
        logger.warning("session_not_found", session_id=session_id)
        raise unauthorized_exception()
    return session


async def get_current_auth_context(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_security),
    db: DatabaseService = Depends(get_database_service),
) -> AuthContext:
    """Resolve an AuthContext from either a user token or a session token in a short-lived session."""
    auth_context = await resolve_auth_context_from_token(db, credentials.credentials)
    if auth_context is None:
        raise unauthorized_exception()
    return auth_context


async def get_current_user_from_any_token(
    auth: AuthContext = Depends(get_current_auth_context),
) -> User:
    """Resolve a User from either a user token or a session token."""
    return auth.user


async def get_approved_user(
    user: User = Depends(get_current_user_from_any_token),
) -> User:
    """Require an approved User resolved from either a session or user token."""
    if not user.is_approved:
        logger.warning("unapproved_user_access_attempt", user_id=user.id)
        raise HTTPException(status_code=403, detail="Account pending approval")
    return user


async def get_current_admin_user(
    session: Session = Depends(get_current_session),
    db: DatabaseService = Depends(get_database_service),
) -> User:
    """Resolve an admin User from a verified session token in a short-lived session."""
    async with db.session() as db_session:
        user = await UserRepository(db_session).get_user(session.user_id)
    if user is None:
        raise unauthorized_exception()
    if not user.is_admin:
        logger.warning("unauthorized_admin_access_attempt", user_id=user.id)
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


async def get_optional_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(optional_bearer_security),
    db: DatabaseService = Depends(get_database_service),
) -> User | None:
    """Return the authenticated user when Bearer credentials are provided, or None if anonymous.

    Raises 401 when Bearer credentials are explicitly supplied but invalid or expired.
    """
    if credentials is None:
        return None
    return (await get_current_auth_context(credentials, db)).user
