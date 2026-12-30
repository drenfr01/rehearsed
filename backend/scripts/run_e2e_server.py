"""Live FastAPI + PostgreSQL server launcher for PR 6g full-stack Playwright E2E tests.

Boots the real FastAPI application against a real PostgreSQL database (including
Alembic migrations, reference seeding, and ADK's ``DatabaseSessionService`` in the
``adk`` schema) while stubbing ONLY external LLM and TTS boundaries via FastAPI
``dependency_overrides`` on the ``ClassroomOrchestrator``, ``TextToSpeech``, and
``SummaryFeedbackGenerator`` boundaries.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import re
import sys
from collections.abc import AsyncGenerator, AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi import FastAPI, HTTPException, Request, WebSocket
from google import genai
from google.adk.models.base_llm import BaseLlm
from google.adk.models.base_llm_connection import BaseLlmConnection
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.sessions import BaseSessionService
from google.genai import decisions as genai_decisions
from google.genai import types
from sqlmodel import Session, select

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.models.user import User  # noqa: E402
from app.schemas.feedback import SummaryFeedbackResponse  # noqa: E402

if TYPE_CHECKING:
    from app.core.adk.orchestrator import ADKClassroomOrchestrator
    from app.core.adk.summary_feedback import SessionSummaryRequest

DEFAULT_E2E_ALLOWED_ORIGINS = "http://127.0.0.1:4201,http://localhost:4201,http://127.0.0.1:4200,http://localhost:4200"
_ALLOWED_E2E_ENVS = frozenset({"development", "dev", "test"})
_DEFAULT_E2E_JWT_SECRET = "e2e-only-jwt-secret-key-at-least-32-bytes-long"  # noqa: S105
_PCM_SILENCE_CHUNK = b"\x00\x00" * 2400  # 100 ms of 24 kHz 16-bit mono PCM
_EXCHANGE_SPEAKER_RE = re.compile(r"<LATEST_EXCHANGE>\s*Teacher:.*?\n([^:\n]+):", re.DOTALL)
_NAME_PREFIX_RE = re.compile(r"Name:\s*([^.\n]+)")
FAIL_TTS_MARKER = "[E2E_FAIL_TTS]"
FAIL_FEEDBACK_MARKER = "[E2E_FAIL_FEEDBACK]"


@dataclass(frozen=True, slots=True)
class E2EUserSpec:
    """Seed specification for a deterministic full-stack E2E user account."""

    email: str
    password: str
    is_admin: bool
    is_approved: bool


E2E_USERS: tuple[E2EUserSpec, ...] = (
    E2EUserSpec("admin.e2e@example.com", "AdminPass123!", is_admin=True, is_approved=True),
    E2EUserSpec("teacher.alpha.e2e@example.com", "TeacherPass123!", is_admin=False, is_approved=True),
    E2EUserSpec("teacher.beta.e2e@example.com", "TeacherPass123!", is_admin=False, is_approved=True),
    E2EUserSpec("pending.teacher.e2e@example.com", "PendingPass123!", is_admin=False, is_approved=False),
)


def validate_e2e_environment(*, app_env: str, database_url: str) -> None:
    """Refuse to start the stubbed E2E server outside development/test or without a DB URL."""
    normalized_env = app_env.strip().lower()
    if normalized_env not in _ALLOWED_E2E_ENVS:
        raise RuntimeError(
            f"Refusing to launch E2E stub server when APP_ENV={app_env!r}; only development or test is allowed."
        )
    if not database_url.strip():
        raise RuntimeError("DATABASE_URL or TEST_DATABASE_URL must be explicitly set for E2E runs.")


def configure_e2e_env() -> str:
    """Apply safe default environment variables for full-stack E2E runs before loading app."""
    db_url = os.getenv("E2E_DATABASE_URL") or os.getenv("DATABASE_URL") or os.getenv("TEST_DATABASE_URL") or ""
    app_env = os.getenv("APP_ENV", "development")
    validate_e2e_environment(app_env=app_env, database_url=db_url)

    os.environ["APP_ENV"] = app_env
    os.environ.pop("TEST_DATABASE_URL", None)
    os.environ["DATABASE_URL"] = db_url
    os.environ.setdefault("ALLOWED_ORIGINS", DEFAULT_E2E_ALLOWED_ORIGINS)
    os.environ.setdefault("JWT_SECRET_KEY", _DEFAULT_E2E_JWT_SECRET)
    os.environ.setdefault("ALLOW_ADK_ORCHESTRATOR", "true")
    os.environ["GOOGLE_CLOUD_PROJECT"] = ""
    os.environ["LANGFUSE_TRACING_ENABLED"] = "false"
    os.environ["LANGFUSE_PUBLIC_KEY"] = ""
    os.environ["LANGFUSE_SECRET_KEY"] = ""
    return db_url


def _extract_latest_user_text(llm_request: LlmRequest) -> str:
    """Extract the most recent user-turn visible text from an ADK ``LlmRequest``."""
    for content in reversed(llm_request.contents or []):
        if content.role != "user" or not content.parts:
            continue
        joined = " ".join(part.text.strip() for part in content.parts if part.text).strip()
        if joined:
            return joined
    return "our math problem"


class E2EStubStudentLlm(BaseLlm):
    """Deterministic ADK ``BaseLlm`` streaming realistic multi-chunk student replies."""

    async def generate_content_async(
        self,
        llm_request: LlmRequest,
        stream: bool = False,
    ) -> AsyncGenerator[LlmResponse]:
        """Yield streamed text deltas (or structured whiteboard JSON) and a final ``LlmResponse``."""
        del stream
        teacher_prompt = _extract_latest_user_text(llm_request)
        excerpt = teacher_prompt[:96]
        usage = types.GenerateContentResponseUsageMetadata(
            prompt_token_count=64,
            candidates_token_count=20,
            thoughts_token_count=4,
            cached_content_token_count=16,
        )
        is_whiteboard_json = (
            llm_request.config is not None and llm_request.config.response_mime_type == "application/json"
        )
        if is_whiteboard_json:
            payload = json.dumps(
                {
                    "dialogue": f'Thinking about "{excerpt}", I added a Student Tank with 3 items.',
                    "whiteboard_actions": [
                        {
                            "action": "add_group",
                            "element_id": "el_e2e_student_tank",
                            "item_count": 3,
                            "label": "Student Tank",
                        }
                    ],
                    "focused_element_id": "el_e2e_student_tank",
                }
            )
            yield LlmResponse(
                content=types.Content(role="model", parts=[types.Part(text=payload)]),
                partial=False,
                turn_complete=True,
                usage_metadata=usage,
            )
            return

        chunks = [
            f'Thinking about "{excerpt}", ',
            "two lines with different slopes will cross at exactly one point.",
        ]
        for chunk in chunks:
            yield LlmResponse(
                content=types.Content(role="model", parts=[types.Part(text=chunk)]),
                partial=True,
                usage_metadata=usage,
            )
        yield LlmResponse(
            content=types.Content(role="model", parts=[types.Part(text="".join(chunks))]),
            partial=False,
            turn_complete=True,
            usage_metadata=usage,
        )


def _pick_unspoken_candidate(criteria: dict[str, str], decision_input: str) -> str:
    """Pick the first student ID whose display name has not yet appeared in recent history."""
    candidate_ids = list(criteria.keys())
    if not candidate_ids:
        return ""
    for student_id, profile in criteria.items():
        match = _NAME_PREFIX_RE.search(profile)
        display_name = match.group(1).strip() if match else student_id
        if f"[{display_name}]:" not in decision_input:
            return student_id
    return candidate_ids[0]


def _extract_speaker_from_inline_prompt(prompt: str) -> str:
    """Return the responding student name from an inline feedback prompt."""
    match = _EXCHANGE_SPEAKER_RE.search(prompt)
    return match.group(1).strip() if match else "the student"


def _build_inline_feedback_json(prompt: str) -> str:
    """Build deterministic ``InlineFeedbackPayload`` JSON referencing the responding student."""
    student_name = _extract_speaker_from_inline_prompt(prompt)
    return json.dumps(
        {"feedback_items": [f"Strong prompt to {student_name}: invite another classmate to compare strategies."]}
    )


def _build_summary_feedback_json(prompt: str) -> str:
    """Build deterministic ``SummaryFeedbackResponse`` JSON reflecting persisted transcript lines."""
    teacher_turns = len(re.findall(r"^Teacher:", prompt, re.MULTILINE))
    payload = SummaryFeedbackResponse(
        lesson_summary=f"Completed a {max(teacher_turns, 1)}-turn classroom discussion exploring linear equations.",
        key_moments="Students articulated how differing slopes guarantee a single point of intersection.",
        overall_feedback="Consistent purposeful questioning kept multiple students engaged.",
        your_strengths="Directly pressed named students to justify their mathematical claims.",
        areas_for_growth="Encourage students to test equivalent fraction slopes explicitly.",
        next_steps="Have two students compare whether the y-intercept must stay the same.",
        celebration="Great job facilitating student-centered mathematical discourse!",
    )
    return payload.model_dump_json()


def _build_voice_ingress_json(schema: types.Schema) -> str:
    """Build deterministic ``VoiceIngressResult`` JSON constrained to allowed student IDs."""
    target_prop = (schema.properties or {}).get("target_student_id")
    enum_values = list(target_prop.enum or []) if target_prop is not None else []
    target_id = enum_values[0] if enum_values else None
    return json.dumps(
        {
            "utterance_text": "Can you explain why different slopes give one solution?",
            "target_student_id": target_id,
        }
    )


class _StubDecisionsApi:
    """Async stub matching ``genai.Client.aio.decisions``."""

    async def create(
        self,
        *,
        model: str,
        input: str,
        questions: dict[str, genai_decisions.ChoiceQuestion],
    ) -> genai_decisions.CreateDecisionResponse:
        """Select a deterministic answering student from ``ChoiceQuestion.criteria``."""
        del model
        answers: dict[str, genai_decisions.ChoiceAnswer] = {}
        for question_id, question in questions.items():
            choice = _pick_unspoken_candidate(dict(question.criteria or {}), input)
            answers[question_id] = genai_decisions.ChoiceAnswer(
                type="choice",
                choice=choice,
                confidence=0.98,
                probabilities={choice: 0.98} if choice else {},
            )
        return genai_decisions.CreateDecisionResponse(answers=answers)


def _is_inline_feedback_schema(schema: Any) -> bool:
    """Return True when ``schema`` is ``InlineFeedbackPayload``."""
    from app.core.adk.inline_feedback import InlineFeedbackPayload

    return schema is InlineFeedbackPayload


def _is_enum_schema(schema: Any, mime: str | None) -> bool:
    """Return True when the request asks for enum-constrained routing output."""
    return mime == "text/x.enum" and isinstance(schema, types.Schema) and bool(schema.enum)


def _is_voice_ingress_schema(schema: Any) -> bool:
    """Return True when ``schema`` matches the structured voice ingress payload."""
    return isinstance(schema, types.Schema) and "utterance_text" in (schema.properties or {})


def _dispatch_stub_model_response(prompt_text: str, schema: Any, mime: str | None) -> str:
    """Resolve deterministic stub text for a single ``models.generate_content`` call."""
    if _is_enum_schema(schema, mime):
        return str(schema.enum[0])
    if _is_inline_feedback_schema(schema):
        if FAIL_FEEDBACK_MARKER in prompt_text:
            raise RuntimeError("Simulated inline feedback failure")
        return _build_inline_feedback_json(prompt_text)
    if schema is SummaryFeedbackResponse:
        return _build_summary_feedback_json(prompt_text)
    if _is_voice_ingress_schema(schema):
        return _build_voice_ingress_json(schema)
    return "Deterministic E2E transcript response."


class _StubModelsApi:
    """Async stub matching ``genai.Client.aio.models``."""

    async def generate_content(
        self,
        *,
        model: str,
        contents: Any,
        config: types.GenerateContentConfig | None = None,
    ) -> SimpleNamespace:
        """Return deterministic responses for enum routing, inline feedback, voice, and summary."""
        del model
        prompt_text = contents if isinstance(contents, str) else ""
        schema = config.response_schema if config is not None else None
        mime = config.response_mime_type if config is not None else None
        return SimpleNamespace(text=_dispatch_stub_model_response(prompt_text, schema, mime))


class E2EStubGenAiClient:
    """In-process stub implementing the async ``genai.Client`` surface used by ADK."""

    def __init__(self) -> None:
        """Initialize stub async ``models`` and ``decisions`` namespaces."""
        self.aio = SimpleNamespace(models=_StubModelsApi(), decisions=_StubDecisionsApi())

    def close(self) -> None:
        """No-op close hook matching ``genai.Client.close()``."""


class E2EStubTextToSpeech:
    """Protocol-compliant ``TextToSpeech`` stub emitting deterministic 24 kHz PCM audio."""

    async def synthesize(
        self,
        *,
        prompt: str,
        text: str,
        voice_name: str,
        model_name: str | None = None,
    ) -> bytes:
        """Return non-empty deterministic audio bytes for buffered synthesis calls."""
        del prompt, voice_name, model_name
        if FAIL_TTS_MARKER in text:
            raise RuntimeError("Simulated TTS failure")
        return _PCM_SILENCE_CHUNK

    async def synthesize_stream(
        self,
        *,
        prompt: str,
        text_stream: AsyncIterator[str],
        voice_name: str,
        model_name: str | None = None,
    ) -> AsyncIterator[bytes]:
        """Drain streamed student text and yield two valid 24 kHz PCM audio chunks."""
        del prompt, voice_name, model_name
        full_text = "".join([chunk async for chunk in text_stream])
        if FAIL_TTS_MARKER in full_text:
            raise RuntimeError("Simulated TTS failure")
        if full_text.strip():
            yield _PCM_SILENCE_CHUNK
            yield _PCM_SILENCE_CHUNK


def seed_e2e_users(session: Session) -> None:
    """Idempotently upsert deterministic admin, teacher, and pending E2E user accounts."""
    for spec in E2E_USERS:
        existing = session.exec(select(User).where(User.email == spec.email)).first()
        hashed = User.hash_password(spec.password)
        if existing is None:
            session.add(
                User(
                    email=spec.email,
                    hashed_password=hashed,
                    is_admin=spec.is_admin,
                    is_approved=spec.is_approved,
                )
            )
            continue
        existing.hashed_password = hashed
        existing.is_admin = spec.is_admin
        existing.is_approved = spec.is_approved
        session.add(existing)
    session.commit()


class _E2EStubLiveConnection(BaseLlmConnection):
    """Deterministic ADK ``BaseLlmConnection`` replying to live text turns with PCM + transcript."""

    def __init__(self) -> None:
        self._responses: asyncio.Queue[LlmResponse | None] = asyncio.Queue()

    async def send_history(self, history: list[types.Content]) -> None:
        del history

    async def send_content(self, content: types.Content) -> None:
        user_text = " ".join(part.text.strip() for part in (content.parts or []) if part.text).strip()
        reply = f'In 1-on-1 live mode about "{user_text[:64]}", different slopes intersect once.'
        await self._responses.put(
            LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[types.Part(inline_data=types.Blob(data=_PCM_SILENCE_CHUNK, mime_type="audio/pcm"))],
                )
            )
        )
        await self._responses.put(
            LlmResponse(
                output_transcription=types.Transcription(text=reply, finished=True),
                partial=False,
            )
        )
        await self._responses.put(LlmResponse(turn_complete=True))

    async def send_realtime(self, blob: types.Blob) -> None:
        del blob

    async def send_context_update(
        self,
        *,
        system_instruction: str | None = None,
        tools: types.ToolListUnion | None = None,
    ) -> None:
        del system_instruction, tools

    async def receive(self) -> AsyncGenerator[LlmResponse]:
        while True:
            item = await self._responses.get()
            if item is None:
                return
            yield item

    async def close(self) -> None:
        await self._responses.put(None)


class E2EStubLiveLlm(BaseLlm):
    """Deterministic ADK ``BaseLlm`` supporting ``Runner.run_live()`` in full-stack E2E runs."""

    client: object = SimpleNamespace(vertexai=False)

    async def generate_content_async(
        self,
        llm_request: LlmRequest,
        stream: bool = False,
    ) -> AsyncGenerator[LlmResponse]:
        """Unused unary interface required by ``BaseLlm``."""
        del llm_request, stream
        if False:
            yield LlmResponse()

    @contextlib.asynccontextmanager
    async def connect(self, llm_request: LlmRequest) -> AsyncGenerator[BaseLlmConnection]:
        """Open a deterministic in-memory ``BaseLlmConnection`` for 1-on-1 Live E2E turns."""
        del llm_request
        yield _E2EStubLiveConnection()


def apply_e2e_dependency_overrides(target_app: FastAPI) -> None:
    """Override ONLY external LLM/TTS FastAPI DI boundaries and disable rate limiting."""
    from app.api.v1.deps import (
        get_classroom_orchestrator,
        get_genai_client,
        get_live_orchestrator,
        get_summary_feedback_generator,
        get_text_to_speech_service,
    )
    from app.core.adk.live_orchestrator import ADKLiveOrchestrator
    from app.core.adk.orchestrator import ADKClassroomOrchestrator, ADKOrchestratorDeps
    from app.core.adk.summary_feedback import generate_adk_summary_feedback
    from app.core.limiter import limiter
    from app.services.database import database_service

    limiter.enabled = False
    stub_client = cast(genai.Client, E2EStubGenAiClient())
    stub_tts = E2EStubTextToSpeech()

    def _orchestrator_override(request: Request) -> ADKClassroomOrchestrator:
        session_service: BaseSessionService | None = getattr(request.app.state, "adk_session_service", None)
        if session_service is None:
            raise HTTPException(status_code=503, detail="ADK session service is not initialized")
        deps = ADKOrchestratorDeps(
            database_service=database_service,
            session_service=session_service,
            genai_client=stub_client,
            model_factory=lambda model_name, _client: E2EStubStudentLlm(model=model_name),
        )
        return ADKClassroomOrchestrator(deps)

    def _live_orchestrator_override(websocket: WebSocket) -> ADKLiveOrchestrator:
        session_service: BaseSessionService | None = getattr(websocket.app.state, "adk_session_service", None)
        if session_service is None:
            raise HTTPException(status_code=503, detail="ADK session service is not initialized")
        return ADKLiveOrchestrator(
            session_service=session_service,
            model_factory=lambda model_name=None: E2EStubLiveLlm(model=model_name or "gemini-live-1"),
        )

    async def _summary_override(
        summary_request: SessionSummaryRequest,
        *,
        database_service: Any,
        client: genai.Client | None = None,
    ) -> SummaryFeedbackResponse | str:
        del client
        return await generate_adk_summary_feedback(
            summary_request,
            database_service=database_service,
            client=stub_client,
        )

    target_app.dependency_overrides[get_classroom_orchestrator] = _orchestrator_override
    target_app.dependency_overrides[get_live_orchestrator] = _live_orchestrator_override
    target_app.dependency_overrides[get_text_to_speech_service] = lambda: stub_tts
    target_app.dependency_overrides[get_summary_feedback_generator] = lambda: _summary_override
    target_app.dependency_overrides[get_genai_client] = lambda: stub_client


def prepare_e2e_database(*, run_migrations: bool = True) -> None:
    """Run Alembic migrations (optional), reference seeders, and E2E account seeding."""
    if run_migrations:
        alembic_cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
        alembic_command.upgrade(alembic_cfg, "head")

    from app.core.logging import logger
    from app.seed_data.cli import seed_all
    from app.services.database import database_service

    seed_all()
    with Session(database_service.engine) as db_session:
        seed_e2e_users(db_session)
    logger.info("e2e_database_prepared", seeded_users=len(E2E_USERS))


def main() -> None:
    """CLI entrypoint booting Uvicorn with the live FastAPI app and E2E DI overrides."""
    parser = argparse.ArgumentParser(description="Run live FastAPI + Postgres backend for PR 6g E2E tests.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8001, help="Bind port (default: 8001)")
    parser.add_argument("--skip-migrations", action="store_true", help="Skip alembic upgrade head")
    args = parser.parse_args()

    configure_e2e_env()
    prepare_e2e_database(run_migrations=not args.skip_migrations)

    import uvicorn

    from app.core.logging import logger
    from app.main import app as live_app

    apply_e2e_dependency_overrides(live_app)
    logger.info("e2e_server_starting", host=args.host, port=args.port)
    uvicorn.run(live_app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
