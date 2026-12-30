"""Admin endpoints for user and global content management."""

import base64

from fastapi import APIRouter, Depends, HTTPException, Request
from google.genai import _interactions_errors
from google.genai.errors import APIError

from app.api.v1.deps import (
    get_content_service,
    get_current_admin_user,
    get_text_to_speech_service,
    get_uow,
    get_voice_designer_service,
)
from app.core.config import settings
from app.core.limiter import limiter
from app.core.logging import logger
from app.core.protocols import TextToSpeech, VoiceDesigner
from app.models.agent import VoiceType
from app.models.agent_llm_config import AgentType
from app.models.user import User
from app.schemas.agent import (
    AgentCreate,
    AgentPersonalityCreate,
    AgentPersonalityResponse,
    AgentPersonalityUpdate,
    AgentResponse,
    AgentUpdate,
    AgentVoiceResponse,
    CustomVoiceCreateRequest,
    CustomVoiceCreateResponse,
    DeleteAgentPersonalityResponse,
    DeleteAgentResponse,
    DeleteAgentVoiceResponse,
    VoicePreviewRequest,
    VoicePreviewResponse,
)
from app.schemas.auth import DeleteUserResponse, UserCreate, UserResponse
from app.schemas.feedback import (
    DeleteFeedbackResponse,
    FeedbackCreate,
    FeedbackResponse,
    FeedbackUpdate,
)
from app.schemas.scenario import (
    DeleteScenarioResponse,
    ScenarioAdminResponse,
    ScenarioCreateRequest,
    ScenarioUpdateRequest,
)
from app.services.content_service import ContentActor, ContentService, to_agent_voice_response
from app.services.database.params import AgentVoiceCreateData
from app.services.database.uow import UnitOfWork
from app.services.voice_design import VoiceDesignSpec, ensure_wav_bytes, is_custom_voice_id
from app.utils.auth import TokenType, create_access_token
from app.utils.sanitization import sanitize_email, validate_password_strength

router = APIRouter()


def _to_user_response(user: User, *, include_token: bool = False) -> UserResponse:
    """Map a User ORM model to UserResponse."""
    if user.id is None:
        raise RuntimeError("User is missing primary key")
    token = create_access_token(str(user.id), token_type=TokenType.USER) if include_token else None
    return UserResponse(
        id=user.id,
        email=user.email,
        is_admin=user.is_admin,
        is_approved=user.is_approved,
        created_at=user.created_at,
        token=token,
    )


# ========== User Management Endpoints ==========


@router.get("/users", response_model=list[UserResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_all_users"][0])
async def list_users(
    request: Request,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> list[UserResponse]:
    """List all users in the system."""
    users = await uow.users.get_all_users()
    return [_to_user_response(u) for u in users]


@router.get("/users/pending", response_model=list[UserResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_pending_users"][0])
async def list_pending_users(
    request: Request,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> list[UserResponse]:
    """List all users pending admin approval."""
    users = await uow.users.get_pending_users()
    return [_to_user_response(u) for u in users]


@router.get("/users/{user_id}", response_model=UserResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_user_by_id"][0])
async def get_user(
    request: Request,
    user_id: int,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> UserResponse:
    """Get a specific user by ID."""
    user = await uow.users.get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return _to_user_response(user)


@router.post("/users", response_model=UserResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["create_user"][0])
async def create_user(
    request: Request,
    user_data: UserCreate,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> UserResponse:
    """Create a new automatically approved user (admin only)."""
    try:
        sanitized_email = sanitize_email(user_data.email)
        password = user_data.password.get_secret_value()
        validate_password_strength(password)
    except ValueError as ve:
        raise HTTPException(status_code=422, detail=str(ve))

    if await uow.users.get_user_by_email(sanitized_email):
        raise HTTPException(status_code=400, detail="Email already registered")

    user = await uow.users.create_user(
        email=sanitized_email,
        password=User.hash_password(password),
        is_approved=True,
    )
    logger.info("admin_created_user", admin_id=admin_user.id, new_user_id=user.id)
    return _to_user_response(user, include_token=True)


@router.put("/users/{user_id}", response_model=UserResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["update_user"][0])
async def update_user(
    request: Request,
    user_id: int,
    email: str | None = None,
    is_admin: bool | None = None,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> UserResponse:
    """Update a user's email or admin status (admin only)."""
    user = await uow.users.get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if user_id == admin_user.id and is_admin is False:
        raise HTTPException(status_code=400, detail="Cannot remove admin status from yourself")

    updated = False
    if email is not None and email != user.email:
        try:
            sanitized_email = sanitize_email(email)
        except ValueError as ve:
            raise HTTPException(status_code=422, detail=str(ve))
        existing_user = await uow.users.get_user_by_email(sanitized_email)
        if existing_user and existing_user.id != user_id:
            raise HTTPException(status_code=400, detail="Email already in use")
        user = await uow.users.update_user_email(user_id, sanitized_email)
        updated = True

    if is_admin is not None and is_admin != user.is_admin:
        user = await uow.users.update_user_admin_status(user_id, is_admin)
        updated = True

    if updated:
        logger.info("admin_updated_user", admin_id=admin_user.id, updated_user_id=user_id)
    return _to_user_response(user)


@router.post("/users/{user_id}/approve", response_model=UserResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["approve_user"][0])
async def approve_user(
    request: Request,
    user_id: int,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> UserResponse:
    """Approve a pending user account (admin only)."""
    user = await uow.users.get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if user.is_approved:
        raise HTTPException(status_code=400, detail="User is already approved")

    approved = await uow.users.approve_user(user_id)
    logger.info("admin_approved_user", admin_id=admin_user.id, approved_user_id=user_id)
    return _to_user_response(approved)


@router.post("/users/{user_id}/reject", response_model=DeleteUserResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["reject_user"][0])
async def reject_user(
    request: Request,
    user_id: int,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> DeleteUserResponse:
    """Reject and delete a pending user account (admin only)."""
    user = await uow.users.get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if user.is_approved:
        raise HTTPException(status_code=400, detail="Cannot reject an already approved user. Use delete instead.")

    await uow.users.delete_user(user_id)
    logger.info("admin_rejected_user", admin_id=admin_user.id, rejected_user_id=user_id)
    return DeleteUserResponse(message="User rejected and deleted")


@router.delete("/users/{user_id}", response_model=DeleteUserResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["delete_user"][0])
async def delete_user(
    request: Request,
    user_id: int,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> DeleteUserResponse:
    """Delete a user and all of their sessions atomically (admin only)."""
    if user_id == admin_user.id:
        raise HTTPException(status_code=400, detail="Cannot delete your own account")

    user = await uow.users.get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    sessions_deleted = await uow.sessions.delete_user_sessions(user_id)
    await uow.users.delete_user(user_id, delete_sessions=False)
    logger.info(
        "admin_deleted_user",
        admin_id=admin_user.id,
        deleted_user_id=user_id,
        sessions_deleted=sessions_deleted,
    )
    return DeleteUserResponse(message="User deleted successfully")


# ========== AgentPersonality Endpoints ==========


@router.get("/agent-personalities", response_model=list[AgentPersonalityResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_all_agent_personalities"][0])
async def list_agent_personalities(
    request: Request,
    admin_user: User = Depends(get_current_admin_user),
    content: ContentService = Depends(get_content_service),
) -> list[AgentPersonalityResponse]:
    """List all agent personalities."""
    return await content.list_personalities(actor=ContentActor.admin())


@router.get("/agent-personalities/{personality_id}", response_model=AgentPersonalityResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_agent_personality_by_id"][0])
async def get_agent_personality(
    request: Request,
    personality_id: int,
    admin_user: User = Depends(get_current_admin_user),
    content: ContentService = Depends(get_content_service),
) -> AgentPersonalityResponse:
    """Get a specific agent personality by ID."""
    return await content.get_personality(personality_id)


@router.post("/agent-personalities", response_model=AgentPersonalityResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["create_agent_personality"][0])
async def create_agent_personality(
    request: Request,
    personality_data: AgentPersonalityCreate,
    admin_user: User = Depends(get_current_admin_user),
    content: ContentService = Depends(get_content_service),
) -> AgentPersonalityResponse:
    """Create a new global agent personality."""
    created = await content.create_personality(personality_data, actor=ContentActor.admin())
    logger.info("admin_created_agent_personality", admin_id=admin_user.id, personality_id=created.id)
    return created


@router.put("/agent-personalities/{personality_id}", response_model=AgentPersonalityResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["update_agent_personality"][0])
async def update_agent_personality(
    request: Request,
    personality_id: int,
    personality_data: AgentPersonalityUpdate,
    admin_user: User = Depends(get_current_admin_user),
    content: ContentService = Depends(get_content_service),
) -> AgentPersonalityResponse:
    """Update an agent personality."""
    updated = await content.update_personality(personality_id, personality_data, actor=ContentActor.admin())
    logger.info("admin_updated_agent_personality", admin_id=admin_user.id, personality_id=personality_id)
    return updated


@router.delete("/agent-personalities/{personality_id}", response_model=DeleteAgentPersonalityResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["delete_agent_personality"][0])
async def delete_agent_personality(
    request: Request,
    personality_id: int,
    admin_user: User = Depends(get_current_admin_user),
    content: ContentService = Depends(get_content_service),
) -> DeleteAgentPersonalityResponse:
    """Delete an agent personality."""
    await content.delete_personality(personality_id, actor=ContentActor.admin())
    logger.info("admin_deleted_agent_personality", admin_id=admin_user.id, personality_id=personality_id)
    return DeleteAgentPersonalityResponse(message="Agent personality deleted successfully")


# ========== Agent Endpoints ==========


@router.get("/agents", response_model=list[AgentResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_all_agents"][0])
async def list_agents(
    request: Request,
    admin_user: User = Depends(get_current_admin_user),
    content: ContentService = Depends(get_content_service),
) -> list[AgentResponse]:
    """List all agents."""
    return await content.list_agents(actor=ContentActor.admin())


@router.get("/agents/{agent_id}", response_model=AgentResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_agent_by_id"][0])
async def get_agent(
    request: Request,
    agent_id: str,
    admin_user: User = Depends(get_current_admin_user),
    content: ContentService = Depends(get_content_service),
) -> AgentResponse:
    """Get a specific agent by ID."""
    return await content.get_agent(agent_id)


@router.post("/agents", response_model=AgentResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["create_agent"][0])
async def create_agent(
    request: Request,
    agent_data: AgentCreate,
    admin_user: User = Depends(get_current_admin_user),
    content: ContentService = Depends(get_content_service),
) -> AgentResponse:
    """Create a new global agent."""
    created = await content.create_agent(agent_data, actor=ContentActor.admin())
    logger.info("admin_created_agent", admin_id=admin_user.id, agent_id=created.id, scenario_id=created.scenario_id)
    return created


@router.put("/agents/{agent_id}", response_model=AgentResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["update_agent"][0])
async def update_agent(
    request: Request,
    agent_id: str,
    agent_data: AgentUpdate,
    admin_user: User = Depends(get_current_admin_user),
    content: ContentService = Depends(get_content_service),
) -> AgentResponse:
    """Update an agent."""
    updated = await content.update_agent(agent_id, agent_data, actor=ContentActor.admin())
    logger.info("admin_updated_agent", admin_id=admin_user.id, agent_id=agent_id, scenario_id=updated.scenario_id)
    return updated


@router.delete("/agents/{agent_id}", response_model=DeleteAgentResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["delete_agent"][0])
async def delete_agent(
    request: Request,
    agent_id: str,
    admin_user: User = Depends(get_current_admin_user),
    content: ContentService = Depends(get_content_service),
) -> DeleteAgentResponse:
    """Delete an agent."""
    await content.delete_agent(agent_id, actor=ContentActor.admin())
    logger.info("admin_deleted_agent", admin_id=admin_user.id, agent_id=agent_id)
    return DeleteAgentResponse(message="Agent deleted successfully")


# ========== Scenario Endpoints ==========


@router.get("/scenarios", response_model=list[ScenarioAdminResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_all_scenarios"][0])
async def list_scenarios(
    request: Request,
    admin_user: User = Depends(get_current_admin_user),
    content: ContentService = Depends(get_content_service),
) -> list[ScenarioAdminResponse]:
    """List all scenarios."""
    return await content.list_scenarios(actor=ContentActor.admin())


@router.get("/scenarios/{scenario_id}", response_model=ScenarioAdminResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_scenario_by_id"][0])
async def get_scenario(
    request: Request,
    scenario_id: int,
    admin_user: User = Depends(get_current_admin_user),
    content: ContentService = Depends(get_content_service),
) -> ScenarioAdminResponse:
    """Get a specific scenario by ID."""
    return await content.get_scenario(scenario_id)


@router.post("/scenarios", response_model=ScenarioAdminResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["create_scenario"][0])
async def create_scenario(
    request: Request,
    scenario_data: ScenarioCreateRequest,
    admin_user: User = Depends(get_current_admin_user),
    content: ContentService = Depends(get_content_service),
) -> ScenarioAdminResponse:
    """Create a new global scenario."""
    created = await content.create_scenario(scenario_data, actor=ContentActor.admin())
    logger.info("admin_created_scenario", admin_id=admin_user.id, scenario_id=created.id)
    return created


@router.put("/scenarios/{scenario_id}", response_model=ScenarioAdminResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["update_scenario"][0])
async def update_scenario(
    request: Request,
    scenario_id: int,
    scenario_data: ScenarioUpdateRequest,
    admin_user: User = Depends(get_current_admin_user),
    content: ContentService = Depends(get_content_service),
) -> ScenarioAdminResponse:
    """Update a scenario."""
    updated = await content.update_scenario(scenario_id, scenario_data, actor=ContentActor.admin())
    logger.info("admin_updated_scenario", admin_id=admin_user.id, scenario_id=scenario_id)
    return updated


@router.delete("/scenarios/{scenario_id}", response_model=DeleteScenarioResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["delete_scenario"][0])
async def delete_scenario(
    request: Request,
    scenario_id: int,
    admin_user: User = Depends(get_current_admin_user),
    content: ContentService = Depends(get_content_service),
) -> DeleteScenarioResponse:
    """Delete a scenario."""
    await content.delete_scenario(scenario_id, actor=ContentActor.admin())
    logger.info("admin_deleted_scenario", admin_id=admin_user.id, scenario_id=scenario_id)
    return DeleteScenarioResponse(message="Scenario deleted successfully")


# ========== Feedback Endpoints ==========


@router.get("/feedback", response_model=list[FeedbackResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_all_feedback"][0])
async def list_feedback(
    request: Request,
    admin_user: User = Depends(get_current_admin_user),
    content: ContentService = Depends(get_content_service),
) -> list[FeedbackResponse]:
    """List all feedback configurations."""
    return await content.list_feedback(actor=ContentActor.admin())


@router.get("/feedback/{feedback_id}", response_model=FeedbackResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_feedback_by_id"][0])
async def get_feedback(
    request: Request,
    feedback_id: int,
    admin_user: User = Depends(get_current_admin_user),
    content: ContentService = Depends(get_content_service),
) -> FeedbackResponse:
    """Get a specific feedback configuration by ID."""
    return await content.get_feedback(feedback_id)


@router.post("/feedback", response_model=FeedbackResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["create_feedback"][0])
async def create_feedback(
    request: Request,
    feedback_data: FeedbackCreate,
    admin_user: User = Depends(get_current_admin_user),
    content: ContentService = Depends(get_content_service),
) -> FeedbackResponse:
    """Create a new global feedback configuration."""
    created = await content.create_feedback(feedback_data, actor=ContentActor.admin())
    logger.info("admin_created_feedback", admin_id=admin_user.id, feedback_id=created.id)
    return created


@router.put("/feedback/{feedback_id}", response_model=FeedbackResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["update_feedback"][0])
async def update_feedback(
    request: Request,
    feedback_id: int,
    feedback_data: FeedbackUpdate,
    admin_user: User = Depends(get_current_admin_user),
    content: ContentService = Depends(get_content_service),
) -> FeedbackResponse:
    """Update a feedback configuration."""
    updated = await content.update_feedback(feedback_id, feedback_data, actor=ContentActor.admin())
    logger.info("admin_updated_feedback", admin_id=admin_user.id, feedback_id=feedback_id)
    return updated


@router.delete("/feedback/{feedback_id}", response_model=DeleteFeedbackResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["delete_feedback"][0])
async def delete_feedback(
    request: Request,
    feedback_id: int,
    admin_user: User = Depends(get_current_admin_user),
    content: ContentService = Depends(get_content_service),
) -> DeleteFeedbackResponse:
    """Delete a feedback configuration."""
    await content.delete_feedback(feedback_id, actor=ContentActor.admin())
    logger.info("admin_deleted_feedback", admin_id=admin_user.id, feedback_id=feedback_id)
    return DeleteFeedbackResponse(message="Feedback deleted successfully")


# ========== AgentVoice & Custom Voice Persona Endpoints ==========


async def _validate_live_fallback_voice(uow: UnitOfWork, fallback_name: str | None) -> str | None:
    """Validate that an optional 1-on-1 Live fallback refers to an existing prebuilt voice."""
    if fallback_name is None or not fallback_name.strip():
        return None
    cleaned = fallback_name.strip()
    voice = await uow.agents.get_agent_voice_by_name(cleaned)
    if voice is None or voice.voice_type != VoiceType.PREBUILT.value or is_custom_voice_id(voice.voice_name):
        raise HTTPException(
            status_code=400, detail=f"Live fallback voice '{cleaned}' must be an existing prebuilt voice"
        )
    return voice.voice_name


_VOICE_API_ERRORS = (APIError, _interactions_errors.APIError, RuntimeError)


def _extract_voice_bad_request_detail(exc: _interactions_errors.BadRequestError) -> str:
    """Return a clean human-readable message from a Vertex AI Voices 400 error."""
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        error_obj = body.get("error")
        if isinstance(error_obj, dict) and isinstance(error_obj.get("message"), str):
            return error_obj["message"]
        if isinstance(body.get("message"), str):
            return body["message"]
    return "Voice generation request was rejected by Vertex AI. Try rephrasing the prompt."


async def _cleanup_provider_voice_quietly(voice_designer: VoiceDesigner, voice_id: str) -> None:
    """Best-effort delete of a freshly created provider voice if DB persistence fails."""
    try:
        await voice_designer.delete_voice(voice_id)
    except _VOICE_API_ERRORS as cleanup_exc:
        logger.warning("custom_voice_orphan_cleanup_failed", voice_id=voice_id, error=str(cleanup_exc))


@router.get("/voices", response_model=list[AgentVoiceResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_all_agent_voices"][0])
async def list_agent_voices(
    request: Request,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> list[AgentVoiceResponse]:
    """List all prebuilt and custom Voice Design agent voices."""
    voices = await uow.agents.get_all_agent_voices()
    return [to_agent_voice_response(v) for v in voices if v.id is not None]


@router.post("/voices", response_model=CustomVoiceCreateResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["create_custom_voice"][0])
async def create_custom_voice(
    request: Request,
    body: CustomVoiceCreateRequest,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
    voice_designer: VoiceDesigner = Depends(get_voice_designer_service),
) -> CustomVoiceCreateResponse:
    """Design or remix a persistent custom voice persona via Vertex AI Voices API."""
    fallback_voice = await _validate_live_fallback_voice(uow, body.live_fallback_voice_name)
    spec = VoiceDesignSpec(
        display_name=body.display_name,
        prompt=body.prompt,
        base_voice=body.base_voice,
        gender=body.gender,
        pitch=body.pitch,
        accent=body.accent,
    )
    try:
        designed = await voice_designer.create_prompted_voice(spec)
    except _interactions_errors.BadRequestError as exc:
        detail = _extract_voice_bad_request_detail(exc)
        logger.warning("admin_create_custom_voice_rejected", admin_id=admin_user.id, error=detail)
        raise HTTPException(status_code=400, detail=detail) from exc
    except _VOICE_API_ERRORS as exc:
        logger.error("admin_create_custom_voice_failed", admin_id=admin_user.id, error=str(exc))
        raise HTTPException(status_code=502, detail="Failed to design custom voice with Vertex AI") from exc

    try:
        saved = await uow.agents.create_agent_voice(
            AgentVoiceCreateData(
                voice_name=designed.voice_id,
                display_name=body.display_name.strip(),
                voice_type=VoiceType.PROMPTED,
                prompt=body.prompt.strip(),
                base_voice=body.base_voice.strip() if body.base_voice and body.base_voice.strip() else None,
                gender=body.gender.strip() if body.gender and body.gender.strip() else None,
                pitch=body.pitch,
                accent=body.accent.strip() if body.accent and body.accent.strip() else None,
                live_fallback_voice_name=fallback_voice,
            )
        )
    except Exception:
        await _cleanup_provider_voice_quietly(voice_designer, designed.voice_id)
        raise

    logger.info(
        "admin_created_custom_voice", admin_id=admin_user.id, voice_id=saved.id, provider_voice_id=saved.voice_name
    )
    base = to_agent_voice_response(saved)
    return CustomVoiceCreateResponse(
        **base.model_dump(),
        sample_audio_base64=designed.sample_audio_base64,
        sample_audio_mime_type=designed.sample_audio_mime_type,
    )


@router.post("/voices/{voice_id}/preview", response_model=VoicePreviewResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["preview_agent_voice"][0])
async def preview_agent_voice(
    request: Request,
    voice_id: int,
    body: VoicePreviewRequest,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
    tts_service: TextToSpeech = Depends(get_text_to_speech_service),
) -> VoicePreviewResponse:
    """Synthesize a short classroom audition sample for any prebuilt or custom voice."""
    voice = await uow.agents.get_agent_voice(voice_id)
    if voice is None:
        raise HTTPException(status_code=404, detail="Agent voice not found")
    tts_model_name = await uow.agent_llm_config.get_model_name_for_agent(AgentType.TTS)
    try:
        raw_audio = await tts_service.synthesize(
            prompt=body.style,
            text=body.text,
            voice_name=voice.voice_name,
            model_name=tts_model_name,
        )
    except (APIError, RuntimeError) as exc:
        logger.error("admin_preview_voice_failed", admin_id=admin_user.id, voice_id=voice_id, error=str(exc))
        raise HTTPException(status_code=502, detail="Failed to synthesize voice preview") from exc

    wav_audio = ensure_wav_bytes(raw_audio)
    return VoicePreviewResponse(
        audio_base64=base64.b64encode(wav_audio).decode("ascii"),
        mime_type="audio/wav",
    )


@router.delete("/voices/{voice_id}", response_model=DeleteAgentVoiceResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["delete_custom_voice"][0])
async def delete_custom_voice(
    request: Request,
    voice_id: int,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
    voice_designer: VoiceDesigner = Depends(get_voice_designer_service),
) -> DeleteAgentVoiceResponse:
    """Delete an unreferenced custom voice persona from Vertex AI and the database."""
    voice = await uow.agents.get_agent_voice(voice_id)
    if voice is None:
        raise HTTPException(status_code=404, detail="Agent voice not found")
    if voice.voice_type != VoiceType.PROMPTED.value:
        raise HTTPException(status_code=400, detail="Prebuilt system voices cannot be deleted")
    assigned_count = await uow.agents.count_agents_using_voice(voice_id)
    if assigned_count > 0:
        raise HTTPException(
            status_code=409,
            detail=f"Voice is currently assigned to {assigned_count} agent(s); reassign them before deleting",
        )
    try:
        await voice_designer.delete_voice(voice.voice_name)
    except _VOICE_API_ERRORS as exc:
        logger.error("admin_delete_custom_voice_failed", admin_id=admin_user.id, voice_id=voice_id, error=str(exc))
        raise HTTPException(status_code=502, detail="Failed to delete custom voice from Vertex AI") from exc

    await uow.agents.delete_agent_voice(voice_id)
    logger.info(
        "admin_deleted_custom_voice", admin_id=admin_user.id, voice_id=voice_id, provider_voice_id=voice.voice_name
    )
    return DeleteAgentVoiceResponse(message="Custom voice deleted successfully")
