"""This file contains the main application entry point."""

import os
from contextlib import asynccontextmanager
from datetime import datetime

from dotenv import load_dotenv
from fastapi import (
    FastAPI,
    Request,
    status,
)
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from langfuse import Langfuse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.api.v1.api import api_router
from app.api.v1.deps import create_artifact_service, text_to_speech_service, voice_designer_service
from app.core.adk.models import build_live_client, build_vertex_client
from app.core.adk.session_service import create_adk_session_service
from app.core.adk.telemetry import setup_adk_telemetry
from app.core.config import Environment, GeminiLiveBackend, settings
from app.core.limiter import limiter
from app.core.logging import logger
from app.core.metrics import setup_metrics
from app.core.middleware import MetricsMiddleware
from app.core.tasks import background_task_registry
from app.services.database import database_service
from app.services.gemini_text_to_speech import GeminiTextToSpeech
from app.services.voice_design import GeminiVoiceDesignService

# Load environment variables
load_dotenv()

# Initialize Langfuse singleton (used by @observe decorators throughout the app)
langfuse = Langfuse(
    public_key=os.getenv("LANGFUSE_PUBLIC_KEY"),
    secret_key=os.getenv("LANGFUSE_SECRET_KEY"),
    base_url=os.getenv("LANGFUSE_BASE_URL", "https://us.cloud.langfuse.com"),
    environment=settings.ENVIRONMENT.value,
)


def _init_tts_service(app: FastAPI) -> None:
    """Bind a shared or dedicated global Vertex ``genai.Client`` onto TTS and voice design services."""
    app.state.tts_genai_client = None
    if settings.ENVIRONMENT == Environment.TEST or not settings.GOOGLE_CLOUD_PROJECT:
        app.state.tts_service = text_to_speech_service
        app.state.voice_designer_service = voice_designer_service
        return
    if settings.TTS_LOCATION == settings.GOOGLE_CLOUD_LOCATION and app.state.genai_client is not None:
        tts_client = app.state.genai_client
    else:
        tts_client = build_vertex_client(location=settings.TTS_LOCATION)
        app.state.tts_genai_client = tts_client
    app.state.tts_service = GeminiTextToSpeech(genai_client=tts_client)
    app.state.voice_designer_service = GeminiVoiceDesignService(genai_client=tts_client)


def _init_live_clients() -> dict[GeminiLiveBackend, object]:
    """Initialize shared Gemini Live clients for every backend with credentials."""
    clients: dict[GeminiLiveBackend, object] = {}
    if settings.GOOGLE_CLOUD_PROJECT:
        clients[GeminiLiveBackend.VERTEXAI] = build_live_client(backend=GeminiLiveBackend.VERTEXAI)
    if settings.GEMINI_LIVE_API_KEY:
        clients[GeminiLiveBackend.AI_STUDIO] = build_live_client(backend=GeminiLiveBackend.AI_STUDIO)
    return clients


async def _init_lifespan_clients(app: FastAPI):
    """Initialize ADK session service, shared GenAI clients, and TTS services once."""
    app.state.adk_session_service = None
    app.state.adk_engine = None
    app.state.genai_client = None
    app.state.live_genai_clients = {}
    if settings.ENVIRONMENT == Environment.TEST:
        _init_tts_service(app)
        return None
    adk_engine = None
    if settings.ALLOW_ADK_ORCHESTRATOR:
        from google.adk.sessions import DatabaseSessionService

        adk_session_service, adk_engine = create_adk_session_service()
        if isinstance(adk_session_service, DatabaseSessionService):
            await adk_session_service.prepare_tables()
        app.state.adk_session_service = adk_session_service
        app.state.adk_engine = adk_engine
    if settings.GOOGLE_CLOUD_PROJECT:
        app.state.genai_client = build_vertex_client()
    app.state.live_genai_clients = _init_live_clients()
    _init_tts_service(app)
    return adk_engine


async def _close_genai_client(client) -> None:
    """Close shared ``google.genai.Client`` HTTP transports cleanly on shutdown."""
    if client is None:
        return
    aio_client = getattr(client, "aio", None)
    if aio_client is not None and hasattr(aio_client, "aclose"):
        await aio_client.aclose()
    if hasattr(client, "close"):
        client.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Handle application startup and shutdown events."""
    app.state.artifact_service = create_artifact_service()
    logger.info(
        "application_startup",
        project_name=settings.PROJECT_NAME,
        version=settings.VERSION,
        api_prefix=settings.API_V1_STR,
        orchestrator_backend=settings.ORCHESTRATOR_BACKEND.value,
    )
    setup_adk_telemetry()
    adk_engine = await _init_lifespan_clients(app)
    yield
    await background_task_registry.drain()
    await _close_genai_client(getattr(app.state, "tts_genai_client", None))
    await _close_genai_client(getattr(app.state, "genai_client", None))
    for live_client in getattr(app.state, "live_genai_clients", {}).values():
        await _close_genai_client(live_client)
    if adk_engine is not None:
        await adk_engine.dispose()
    await database_service.dispose_async()
    if settings.LANGFUSE_PUBLIC_KEY and settings.LANGFUSE_SECRET_KEY:
        langfuse.flush()
        langfuse.shutdown()
    logger.info("application_shutdown")


def _custom_generate_unique_id(route: APIRoute) -> str:
    """Generate concise, deterministic OpenAPI operationIds (<tag>_<route_name>)."""
    tag = str(route.tags[0]).replace("-", "_") if route.tags else "default"
    return f"{tag}_{route.name}"


app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    description=settings.DESCRIPTION,
    openapi_url=f"{settings.API_V1_STR}/openapi.json",
    generate_unique_id_function=_custom_generate_unique_id,
    lifespan=lifespan,
)

# Set up Prometheus metrics
setup_metrics(app)

# Add custom metrics middleware
app.add_middleware(MetricsMiddleware)

# Set up rate limiter exception handler
app.state.limiter = limiter


async def _handle_rate_limit_exceeded(request: Request, exc: Exception) -> Response:
    """Delegate RateLimitExceeded errors to slowapi's default handler."""
    if not isinstance(exc, RateLimitExceeded):
        raise exc
    return _rate_limit_exceeded_handler(request, exc)


app.add_exception_handler(RateLimitExceeded, _handle_rate_limit_exceeded)


# Add validation exception handler
@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """Handle validation errors from request data.

    Args:
        request: The request that caused the validation error
        exc: The validation error

    Returns:
        JSONResponse: A formatted error response
    """
    # Log the validation error
    logger.error(
        "validation_error",
        client_host=request.client.host if request.client else "unknown",
        path=request.url.path,
        errors=str(exc.errors()),
    )

    # Format the errors to be more user-friendly
    formatted_errors = []
    for error in exc.errors():
        loc = " -> ".join([str(loc_part) for loc_part in error["loc"] if loc_part != "body"])
        formatted_errors.append({"field": loc, "message": error["msg"]})

    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={"detail": "Validation error", "errors": formatted_errors},
    )


# Set up CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include API router
app.include_router(api_router, prefix=settings.API_V1_STR)


@app.get("/")
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["root"][0])
async def root(request: Request):
    """Root endpoint returning basic API information."""
    logger.info("root_endpoint_called")
    return {
        "name": settings.PROJECT_NAME,
        "version": settings.VERSION,
        "status": "healthy",
        "environment": settings.ENVIRONMENT.value,
        "swagger_url": "/docs",
        "redoc_url": "/redoc",
    }


@app.get("/health", tags=["system"])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["health"][0])
async def health_check(request: Request) -> JSONResponse:
    """Health check endpoint with environment-specific information.

    Returns:
        Dict[str, Any]: Health status information
    """
    logger.info("health_check_called")

    # Check database connectivity
    db_healthy = await database_service.health_check()

    response = {
        "status": "healthy" if db_healthy else "degraded",
        "version": settings.VERSION,
        "environment": settings.ENVIRONMENT.value,
        "components": {"api": "healthy", "database": "healthy" if db_healthy else "unhealthy"},
        "timestamp": datetime.now().isoformat(),
    }

    # If DB is unhealthy, set the appropriate status code
    status_code = status.HTTP_200_OK if db_healthy else status.HTTP_503_SERVICE_UNAVAILABLE

    return JSONResponse(content=response, status_code=status_code)
