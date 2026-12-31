"""Application configuration management.

This module handles environment-specific configuration loading, parsing, and management
for the application. It includes environment detection, .env file loading, and
configuration value parsing.
"""

import hashlib
import hmac
import logging
import os
from enum import StrEnum
from pathlib import Path

from dotenv import load_dotenv

from app.models.simulation import OrchestratorBackend

_config_logger = logging.getLogger(__name__)
_DEV_RESEARCH_SUBJECT_SALT = "dev-only-research-subject-salt"


# Define environment types
class Environment(StrEnum):
    """Application environment types.

    Defines the possible environments the application can run in:
    development, staging, production, and test.
    """

    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"
    TEST = "test"


class GeminiLiveBackend(StrEnum):
    """API backend selector for 1-on-1 Gemini Live voice sessions."""

    AI_STUDIO = "ai_studio"
    VERTEXAI = "vertexai"


# Determine environment
def get_environment() -> Environment:
    """Get the current environment.

    Returns:
        Environment: The current environment (development, staging, production, or test)
    """
    match os.getenv("APP_ENV", "development").lower():
        case "production" | "prod":
            return Environment.PRODUCTION
        case "staging" | "stage":
            return Environment.STAGING
        case "test":
            return Environment.TEST
        case _:
            return Environment.DEVELOPMENT


# Load appropriate .env file based on environment
def load_env_file():
    """Load environment-specific .env file."""
    env = get_environment()
    _config_logger.debug("Loading environment: %s", env)
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))

    # Define env files in priority order
    env_files = [
        os.path.join(base_dir, f".env.{env.value}.local"),
        os.path.join(base_dir, f".env.{env.value}"),
        os.path.join(base_dir, ".env.local"),
        os.path.join(base_dir, ".env"),
    ]

    # Load the first env file that exists
    for env_file in env_files:
        if os.path.isfile(env_file):
            load_dotenv(dotenv_path=env_file)
            _config_logger.debug("Loaded environment from %s", env_file)
            return env_file

    # Fall back to default if no env file found
    return None


ENV_FILE = load_env_file()


# Parse list values from environment variables
def parse_list_from_env(env_key, default=None):
    """Parse a comma-separated list from an environment variable."""
    value = os.getenv(env_key)
    if not value:
        return default or []

    # Remove surrounding whitespace and quotes if they exist
    value = value.strip().strip("\"'")
    items = [item.strip() for item in value.split(",") if item.strip()]
    return items if items else (default or [])


# Parse dict of lists from environment variables with prefix
def parse_dict_of_lists_from_env(prefix, default_dict=None):
    """Parse dictionary of lists from environment variables with a common prefix."""
    result = default_dict or {}

    # Look for all env vars with the given prefix
    for key, value in os.environ.items():
        if key.startswith(prefix):
            endpoint = key[len(prefix) :].lower()  # Extract endpoint name
            # Parse the values for this endpoint
            if value:
                value = value.strip("\"'")
                if "," in value:
                    result[endpoint] = [item.strip() for item in value.split(",") if item.strip()]
                else:
                    result[endpoint] = [value]

    return result


class Settings:
    """Application settings without using pydantic."""

    def __init__(self):
        """Initialize application settings from environment variables.

        Loads and sets all configuration values from environment variables,
        with appropriate defaults for each setting. Also applies
        environment-specific overrides based on the current environment.
        """
        # Set the environment
        self.ENVIRONMENT = get_environment()

        # Application Settings
        self.PROJECT_NAME = os.getenv("PROJECT_NAME", "Rehearsed")
        self.VERSION = os.getenv("VERSION", "1.0.0")
        self.DESCRIPTION = os.getenv("DESCRIPTION", "Teacher simulation platform powered by FastAPI and Google ADK")
        self.API_V1_STR = os.getenv("API_V1_STR", "/api/v1")
        self.DEBUG = os.getenv("DEBUG", "false").lower() in ("true", "1", "t", "yes")

        # CORS Settings
        self.ALLOWED_ORIGINS = parse_list_from_env("ALLOWED_ORIGINS", ["http://localhost:4200"])
        if "*" in self.ALLOWED_ORIGINS:
            raise ValueError("ALLOWED_ORIGINS must not contain wildcard '*'")

        # Langfuse Configuration
        self.LANGFUSE_PUBLIC_KEY = os.getenv("LANGFUSE_PUBLIC_KEY", "")
        self.LANGFUSE_SECRET_KEY = os.getenv("LANGFUSE_SECRET_KEY", "")
        self.LANGFUSE_BASE_URL = os.getenv("LANGFUSE_BASE_URL", "https://us.cloud.langfuse.com")

        # LLM & Google Cloud Configuration
        self.GOOGLE_CLOUD_PROJECT = os.getenv("GOOGLE_CLOUD_PROJECT", "")
        self.GOOGLE_CLOUD_LOCATION = os.getenv("GOOGLE_CLOUD_LOCATION", "")
        self.LLM_API_KEY = os.getenv("LLM_API_KEY", "")
        self.LLM_MODEL = os.getenv("LLM_MODEL", "gemini-helium")
        self.LLM_ANSWERING_STUDENT_MODEL = os.getenv("LLM_ANSWERING_STUDENT_MODEL", "gemini-decision-2")
        self.DEFAULT_LLM_TEMPERATURE = float(os.getenv("DEFAULT_LLM_TEMPERATURE", "0.2"))
        self.MAX_OUTPUT_TOKENS_VOICE_INGRESS = int(os.getenv("MAX_OUTPUT_TOKENS_VOICE_INGRESS", "512"))
        self.MAX_OUTPUT_TOKENS_ROUTER = int(os.getenv("MAX_OUTPUT_TOKENS_ROUTER", "64"))
        self.MAX_OUTPUT_TOKENS_STUDENT = int(os.getenv("MAX_OUTPUT_TOKENS_STUDENT", "1024"))
        self.MAX_OUTPUT_TOKENS_STUDENT_WHITEBOARD = int(os.getenv("MAX_OUTPUT_TOKENS_STUDENT_WHITEBOARD", "1536"))
        self.MAX_OUTPUT_TOKENS_WHITEBOARD_SKETCH = int(os.getenv("MAX_OUTPUT_TOKENS_WHITEBOARD_SKETCH", "4096"))
        self.WHITEBOARD_SKETCH_MODEL = os.getenv("WHITEBOARD_SKETCH_MODEL", self.LLM_MODEL)
        self.WHITEBOARD_SKETCH_TIMEOUT_SECONDS = float(os.getenv("WHITEBOARD_SKETCH_TIMEOUT_SECONDS", "12.0"))
        self.MAX_OUTPUT_TOKENS_INLINE_FEEDBACK = int(os.getenv("MAX_OUTPUT_TOKENS_INLINE_FEEDBACK", "1024"))
        self.MAX_OUTPUT_TOKENS_SUMMARY_FEEDBACK = int(os.getenv("MAX_OUTPUT_TOKENS_SUMMARY_FEEDBACK", "16384"))
        self.LLM_HTTP_TIMEOUT_MS = int(os.getenv("LLM_HTTP_TIMEOUT_MS", "30000"))
        self.LLM_HTTP_RETRY_ATTEMPTS = int(os.getenv("LLM_HTTP_RETRY_ATTEMPTS", "2"))
        self.GEMINI_LIVE_MODEL = os.getenv("GEMINI_LIVE_MODEL", "gemini-live-1")
        self.GEMINI_LIVE_BACKEND = GeminiLiveBackend(
            os.getenv("GEMINI_LIVE_BACKEND", GeminiLiveBackend.VERTEXAI.value).strip().lower()
        )
        self.GEMINI_LIVE_API_KEY = os.getenv("GEMINI_LIVE_API_KEY", self.LLM_API_KEY)
        self.GEMINI_LIVE_LOCATION = os.getenv("GEMINI_LIVE_LOCATION", "us-central1")
        self.GEMINI_LIVE_API_VERSION = os.getenv("GEMINI_LIVE_API_VERSION", "")
        self.GEMINI_LIVE_LANGUAGE_CODE = os.getenv("GEMINI_LIVE_LANGUAGE_CODE", "en-US")
        self.GEMINI_LIVE_VAD_SILENCE_MS = int(os.getenv("GEMINI_LIVE_VAD_SILENCE_MS", "450"))
        self.GEMINI_LIVE_PRE_AUTH_TIMEOUT_SECONDS = float(os.getenv("GEMINI_LIVE_PRE_AUTH_TIMEOUT_SECONDS", "5.0"))
        self.GEMINI_LIVE_MAX_WS_FRAME_BYTES = int(os.getenv("GEMINI_LIVE_MAX_WS_FRAME_BYTES", str(64 * 1024)))
        self.GEMINI_LIVE_MAX_WHITEBOARD_FRAME_BYTES = int(
            os.getenv("GEMINI_LIVE_MAX_WHITEBOARD_FRAME_BYTES", str(2 * 1024 * 1024))
        )
        self.GEMINI_LIVE_IDLE_TIMEOUT_SECONDS = float(os.getenv("GEMINI_LIVE_IDLE_TIMEOUT_SECONDS", "300.0"))
        self.GEMINI_LIVE_MAX_DURATION_SECONDS = float(os.getenv("GEMINI_LIVE_MAX_DURATION_SECONDS", "1800.0"))
        self.GEMINI_LIVE_HEARTBEAT_INTERVAL_SECONDS = float(
            os.getenv("GEMINI_LIVE_HEARTBEAT_INTERVAL_SECONDS", "20.0")
        )
        self.GEMINI_LIVE_LEASE_TTL_SECONDS = int(os.getenv("GEMINI_LIVE_LEASE_TTL_SECONDS", "60"))
        self.GEMINI_LIVE_MAX_CONCURRENT_PER_USER = int(os.getenv("GEMINI_LIVE_MAX_CONCURRENT_PER_USER", "2"))
        self.GEMINI_LIVE_CONNECT_RATE_LIMIT_MAX = int(os.getenv("GEMINI_LIVE_CONNECT_RATE_LIMIT_MAX", "10"))
        self.GEMINI_LIVE_CONNECT_RATE_LIMIT_WINDOW_SECONDS = int(
            os.getenv("GEMINI_LIVE_CONNECT_RATE_LIMIT_WINDOW_SECONDS", "60")
        )
        self.TTS_MODEL = os.getenv("TTS_MODEL", "gemini-3.8-flash-lite-tts")
        self.TTS_VOICE_DESIGN_MODEL = os.getenv("TTS_VOICE_DESIGN_MODEL", "gemini-3.8-flash-tts")
        self.TTS_LOCATION = os.getenv("TTS_LOCATION", "global")
        self.TTS_LANGUAGE_CODE = os.getenv("TTS_LANGUAGE_CODE", "")

        # ADK Orchestrator Configuration
        self.ORCHESTRATOR_BACKEND: OrchestratorBackend = OrchestratorBackend(
            os.getenv("ORCHESTRATOR_BACKEND", OrchestratorBackend.ADK.value).lower()
        )
        self.ADK_MAX_HISTORY_EVENTS = int(os.getenv("ADK_MAX_HISTORY_EVENTS", "80"))
        self.ADK_POSTGRES_POOL_SIZE = int(os.getenv("ADK_POSTGRES_POOL_SIZE", "5"))
        self.ADK_POSTGRES_MAX_OVERFLOW = int(os.getenv("ADK_POSTGRES_MAX_OVERFLOW", "5"))
        self.TURN_LEASE_TTL_SECONDS = int(os.getenv("TURN_LEASE_TTL_SECONDS", "120"))
        self.SSE_HEARTBEAT_INTERVAL_SECONDS = float(os.getenv("SSE_HEARTBEAT_INTERVAL_SECONDS", "15.0"))

        # Research, Versioning & Artifact Storage
        self.APP_VERSION = os.getenv("APP_VERSION", "dev")
        self.PROMPT_TEMPLATE_VERSION = os.getenv("PROMPT_TEMPLATE_VERSION", "v1")
        self.GCS_ARTIFACTS_BUCKET = os.getenv("GCS_ARTIFACTS_BUCKET", "")
        self.RESEARCH_SUBJECT_SALT = os.getenv("RESEARCH_SUBJECT_SALT", "")
        self.ALLOW_ADK_ORCHESTRATOR = os.getenv("ALLOW_ADK_ORCHESTRATOR", "true").lower() in ("true", "1", "t", "yes")

        # JWT Configuration
        self.JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY", "")
        self.JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")
        self.JWT_ACCESS_TOKEN_EXPIRE_DAYS = int(os.getenv("JWT_ACCESS_TOKEN_EXPIRE_DAYS", "7"))
        self.JWT_USER_TOKEN_EXPIRE_MINUTES = int(os.getenv("JWT_USER_TOKEN_EXPIRE_MINUTES", "15"))

        # Logging Configuration
        self.LOG_DIR = Path(os.getenv("LOG_DIR", "../logs/backend"))
        self.LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
        self.LOG_FORMAT = os.getenv("LOG_FORMAT", "json")  # "json" or "console"

        # Postgres Configuration
        self.POSTGRES_HOST = os.getenv("POSTGRES_HOST", "localhost")
        self.POSTGRES_PORT = int(os.getenv("POSTGRES_PORT", "5432"))
        self.POSTGRES_DB = os.getenv("POSTGRES_DB", "rehearsed")
        self.POSTGRES_USER = os.getenv("POSTGRES_USER", "postgres")
        self.POSTGRES_PASSWORD = os.getenv("POSTGRES_PASSWORD", "postgres")
        self.POSTGRES_POOL_SIZE = int(os.getenv("POSTGRES_POOL_SIZE", "5"))
        self.POSTGRES_MAX_OVERFLOW = int(os.getenv("POSTGRES_MAX_OVERFLOW", "5"))
        self.POSTGRES_POOL_TIMEOUT = int(os.getenv("POSTGRES_POOL_TIMEOUT", "30"))
        self.POSTGRES_POOL_RECYCLE = int(os.getenv("POSTGRES_POOL_RECYCLE", "1800"))

        # Rate Limiting Configuration
        self.RATE_LIMIT_DEFAULT = parse_list_from_env("RATE_LIMIT_DEFAULT", ["200 per day", "50 per hour"])

        # Rate limit endpoints defaults
        default_endpoints = {
            "get_all_users": ["10 per minute"],
            "get_user_by_id": ["10 per minute"],
            "create_user": ["10 per minute"],
            "update_user": ["10 per minute"],
            "delete_user": ["10 per minute"],
            "get_all_scenarios": ["10 per minute"],
            "get_scenario_by_id": ["10 per minute"],
            "create_simulation_session": ["20 per minute"],
            "list_simulation_sessions": ["60 per minute"],
            "get_simulation_session": ["60 per minute"],
            "delete_simulation_session": ["20 per minute"],
            "stream_session_turn": ["30 per minute"],
            "get_session_messages": ["60 per minute"],
            "create_session_summary_feedback": ["15 per minute"],
            "get_session_whiteboard": ["60 per minute"],
            "get_session_artifact": ["60 per minute"],
            "export_simulation_session": ["20 per minute"],
            "get_all_agent_voices": ["10 per minute"],
            "create_custom_voice": ["5 per minute"],
            "preview_agent_voice": ["15 per minute"],
            "delete_custom_voice": ["10 per minute"],
            "get_all_agent_personalities": ["10 per minute"],
            "get_agent_personality_by_id": ["10 per minute"],
            "create_agent_personality": ["10 per minute"],
            "update_agent_personality": ["10 per minute"],
            "delete_agent_personality": ["10 per minute"],
            "get_all_agents": ["10 per minute"],
            "get_agent_by_id": ["10 per minute"],
            "create_agent": ["10 per minute"],
            "update_agent": ["10 per minute"],
            "delete_agent": ["10 per minute"],
            "get_all_feedback": ["10 per minute"],
            "get_feedback_by_id": ["10 per minute"],
            "create_feedback": ["10 per minute"],
            "update_feedback": ["10 per minute"],
            "delete_feedback": ["10 per minute"],
            "create_scenario": ["10 per minute"],
            "update_scenario": ["10 per minute"],
            "delete_scenario": ["10 per minute"],
            "login": ["20 per minute"],
            "register": ["5 per minute"],
            "get_pending_users": ["10 per minute"],
            "approve_user": ["10 per minute"],
            "reject_user": ["10 per minute"],
            "root": ["10 per minute"],
            "health": ["20 per minute"],
        }

        # Update rate limit endpoints from environment variables
        self.RATE_LIMIT_ENDPOINTS = default_endpoints.copy()
        for endpoint in default_endpoints:
            env_key = f"RATE_LIMIT_{endpoint.upper()}"
            value = parse_list_from_env(env_key)
            if value:
                self.RATE_LIMIT_ENDPOINTS[endpoint] = value

        # Evaluation Configuration
        self.EVALUATION_LLM = os.getenv("EVALUATION_LLM", "gpt-4o-mini")
        self.EVALUATION_BASE_URL = os.getenv("EVALUATION_BASE_URL", "https://api.openai.com/v1")
        self.EVALUATION_API_KEY = os.getenv("EVALUATION_API_KEY", self.LLM_API_KEY)
        self.EVALUATION_SLEEP_TIME = int(os.getenv("EVALUATION_SLEEP_TIME", "10"))

        # Apply environment-specific settings
        self.apply_environment_settings()

        if self.ENVIRONMENT != Environment.TEST:
            if not self.JWT_SECRET_KEY or len(self.JWT_SECRET_KEY) < 32:
                raise ValueError(
                    "JWT_SECRET_KEY must be set to a value of at least 32 characters in non-test environments"
                )

        if self.ENVIRONMENT in (Environment.STAGING, Environment.PRODUCTION):
            if not self.RESEARCH_SUBJECT_SALT or len(self.RESEARCH_SUBJECT_SALT) < 32:
                raise ValueError(
                    "RESEARCH_SUBJECT_SALT must be set to a value of at least 32 characters in staging and production"
                )

    def apply_environment_settings(self):
        """Apply environment-specific settings based on the current environment."""
        env_settings = {
            Environment.DEVELOPMENT: {
                "DEBUG": True,
                "LOG_LEVEL": "DEBUG",
                "LOG_FORMAT": "console",
                "RATE_LIMIT_DEFAULT": ["1000 per day", "200 per hour"],
            },
            Environment.STAGING: {
                "DEBUG": False,
                "LOG_LEVEL": "INFO",
                "RATE_LIMIT_DEFAULT": ["500 per day", "100 per hour"],
            },
            Environment.PRODUCTION: {
                "DEBUG": False,
                "LOG_LEVEL": "WARNING",
                "RATE_LIMIT_DEFAULT": ["200 per day", "50 per hour"],
            },
            Environment.TEST: {
                "DEBUG": True,
                "LOG_LEVEL": "DEBUG",
                "LOG_FORMAT": "console",
                "RATE_LIMIT_DEFAULT": ["1000 per day", "1000 per hour"],  # Relaxed for testing
            },
        }

        # Get settings for current environment
        current_env_settings = env_settings.get(self.ENVIRONMENT, {})

        # Apply settings if not explicitly set in environment variables
        for key, value in current_env_settings.items():
            env_var_name = key.upper()
            # Only override if environment variable wasn't explicitly set
            if env_var_name not in os.environ:
                setattr(self, key, value)


# Create settings instance
settings = Settings()


def compute_research_subject_id(user_id: int) -> str:
    """Compute a deterministic, opaque HMAC pseudonym for IRB-safe telemetry."""
    secret = settings.RESEARCH_SUBJECT_SALT
    if not secret:
        if settings.ENVIRONMENT in (Environment.STAGING, Environment.PRODUCTION):
            raise RuntimeError("RESEARCH_SUBJECT_SALT must be configured in staging and production")
        secret = _DEV_RESEARCH_SUBJECT_SALT
    digest = hmac.new(secret.encode("utf-8"), f"user:{user_id}".encode(), hashlib.sha256).hexdigest()
    return f"subj_{digest[:16]}"
