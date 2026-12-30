"""Agent, AgentPersonality, and AgentVoice schemas for admin endpoints."""

from datetime import datetime

from pydantic import BaseModel, Field

from app.models.agent import VoicePitch, VoiceType

# ========== AgentVoice Schemas ==========


class AgentVoiceResponse(BaseModel):
    """Response model for prebuilt and custom Voice Design agent voices."""

    id: int = Field(..., description="Voice ID")
    voice_name: str = Field(..., description="Provider voice name or stored custom voice ID")
    display_name: str | None = Field(default=None, description="Human-friendly display label for UI dropdowns")
    voice_type: VoiceType = Field(default=VoiceType.PREBUILT, description="Prebuilt catalog or prompted custom voice")
    prompt: str | None = Field(default=None, description="Natural-language Voice Design prompt")
    base_voice: str | None = Field(default=None, description="Optional base voice remixed during Voice Design")
    gender: str | None = Field(default=None, description="Optional perceived voice gender metadata")
    pitch: VoicePitch | None = Field(default=None, description="Optional perceived voice pitch hint")
    accent: str | None = Field(default=None, description="Optional regional accent descriptor")
    live_fallback_voice_name: str | None = Field(
        default=None,
        description="Prebuilt voice name used as fallback in 1-on-1 Gemini Live sessions",
    )
    created_at: datetime | None = Field(default=None, description="When the voice record was created")


class CustomVoiceCreateRequest(BaseModel):
    """Request payload for designing or remixing a persistent custom voice persona."""

    display_name: str = Field(
        ..., description="Display name shown in admin and agent voice pickers", min_length=2, max_length=120
    )
    prompt: str = Field(
        ...,
        description="Natural-language description of speaker age, timbre, accent, and delivery",
        min_length=10,
        max_length=1000,
    )
    base_voice: str | None = Field(
        default=None,
        description="Optional prebuilt voice name or custom voice ID to remix",
        max_length=128,
    )
    gender: str | None = Field(
        default=None, description="Optional gender descriptor (female, male, neutral)", max_length=32
    )
    pitch: VoicePitch | None = Field(default=None, description="Optional pitch hint (low, medium, high)")
    accent: str | None = Field(default=None, description="Optional regional accent descriptor", max_length=64)
    live_fallback_voice_name: str | None = Field(
        default=None,
        description="Optional prebuilt voice name used for 1-on-1 Gemini Live sessions",
        max_length=128,
    )


class CustomVoiceCreateResponse(AgentVoiceResponse):
    """Created custom voice metadata along with optional audition sample audio."""

    sample_audio_base64: str | None = Field(default=None, description="Base64-encoded sample audio from Voice Design")
    sample_audio_mime_type: str | None = Field(default=None, description="MIME type of ``sample_audio_base64``")


class VoicePreviewRequest(BaseModel):
    """Request payload to audition an agent voice on a sample classroom utterance."""

    text: str = Field(
        default="Wait, if the slope is two-fifths, doesn't the line still cross at one?",
        description="Sample utterance to synthesize",
        min_length=1,
        max_length=500,
    )
    style: str = Field(
        default="Speak naturally as a curious middle school student in a classroom discussion.",
        description="Delivery style metadata passed via speech_metadata.style",
        max_length=300,
    )


class VoicePreviewResponse(BaseModel):
    """Synthesized audition audio encoded as base64 WAV."""

    audio_base64: str = Field(..., description="Base64-encoded playable WAV audio")
    mime_type: str = Field(default="audio/wav", description="Audio MIME type")


class DeleteAgentVoiceResponse(BaseModel):
    """Response model for deleting a custom agent voice."""

    message: str = Field(..., description="Success message")


# ========== AgentPersonality Schemas ==========


class AgentPersonalityCreate(BaseModel):
    """Request model for creating an agent personality.

    Attributes:
        name: Name of the personality
        personality_description: Description of the personality traits
    """

    name: str = Field(..., description="Name of the personality", min_length=2)
    personality_description: str = Field(..., description="Description of the personality traits", min_length=10)


class AgentPersonalityUpdate(BaseModel):
    """Request model for updating an agent personality.

    Attributes:
        name: Optional new name
        personality_description: Optional new description
    """

    name: str | None = Field(None, description="Name of the personality", min_length=2)
    personality_description: str | None = Field(
        None, description="Description of the personality traits", min_length=10
    )


class AgentPersonalityResponse(BaseModel):
    """Response model for agent personality operations.

    Attributes:
        id: Personality ID
        name: Name of the personality
        personality_description: Description of the personality traits
        created_at: When the personality was created
        owner_id: Owner user ID (None means global)
        is_global: Whether this is a global personality
    """

    id: int = Field(..., description="Personality ID")
    name: str = Field(..., description="Name of the personality")
    personality_description: str = Field(..., description="Description of the personality traits")
    created_at: datetime = Field(..., description="When the personality was created")
    owner_id: int | None = Field(None, description="Owner user ID (None means global)")
    is_global: bool = Field(default=True, description="Whether this is a global personality")


class DeleteAgentPersonalityResponse(BaseModel):
    """Response model for agent personality deletion.

    Attributes:
        message: Success message
    """

    message: str = Field(..., description="Success message")


# ========== Agent Schemas ==========


class AgentCreate(BaseModel):
    """Request model for creating an agent.

    Attributes:
        id: Agent ID (unique identifier)
        name: Name of the agent
        scenario_id: ID of the scenario this agent belongs to
        agent_personality_id: ID of the agent's personality
        voice: Voice identifier for TTS
        display_text_color: Color for display
        objective: Agent's objective
        instructions: Agent's instructions
        constraints: Agent's constraints
        context: Agent's context
    """

    id: str = Field(..., description="Agent ID (unique identifier)", min_length=2)
    name: str = Field(..., description="Name of the agent", min_length=2)
    scenario_id: int = Field(..., description="ID of the scenario this agent belongs to")
    agent_personality_id: int = Field(..., description="ID of the agent's personality")
    voice: str = Field(default="", description="Voice identifier for TTS")
    display_text_color: str = Field(default="", description="Color for display")
    avatar_gcs_uri: str = Field(default="", description="Avatar image file path")
    objective: str = Field(default="", description="Agent's objective")
    instructions: str = Field(default="", description="Agent's instructions")
    constraints: str = Field(default="", description="Agent's constraints")
    context: str = Field(default="", description="Agent's context")


class AgentUpdate(BaseModel):
    """Request model for updating an agent.

    Attributes:
        name: Optional new name
        scenario_id: Optional new scenario ID
        agent_personality_id: Optional new personality ID
        voice: Optional new voice
        display_text_color: Optional new display color
        objective: Optional new objective
        instructions: Optional new instructions
        constraints: Optional new constraints
        context: Optional new context
    """

    name: str | None = Field(None, description="Name of the agent", min_length=2)
    scenario_id: int | None = Field(None, description="ID of the scenario this agent belongs to")
    agent_personality_id: int | None = Field(None, description="ID of the agent's personality")
    voice: str | None = Field(None, description="Voice identifier for TTS")
    display_text_color: str | None = Field(None, description="Color for display")
    avatar_gcs_uri: str | None = Field(None, description="Avatar image file path")
    objective: str | None = Field(None, description="Agent's objective")
    instructions: str | None = Field(None, description="Agent's instructions")
    constraints: str | None = Field(None, description="Agent's constraints")
    context: str | None = Field(None, description="Agent's context")


class AgentResponse(BaseModel):
    """Response model for agent operations.

    Attributes:
        id: Agent ID
        name: Name of the agent
        scenario_id: ID of the scenario this agent belongs to
        agent_personality_id: ID of the agent's personality
        agent_personality: Optional agent personality object
        voice: Voice identifier for TTS
        display_text_color: Color for display
        objective: Agent's objective
        instructions: Agent's instructions
        constraints: Agent's constraints
        context: Agent's context
        created_at: When the agent was created
        owner_id: Owner user ID (None means global)
        is_global: Whether this is a global agent
    """

    id: str = Field(..., description="Agent ID")
    name: str = Field(..., description="Name of the agent")
    scenario_id: int = Field(..., description="ID of the scenario this agent belongs to")
    agent_personality_id: int = Field(..., description="ID of the agent's personality")
    agent_personality: AgentPersonalityResponse | None = Field(None, description="Agent personality object")
    voice: str = Field(..., description="Voice identifier for TTS")
    display_text_color: str = Field(..., description="Color for display")
    avatar_gcs_uri: str = Field(default="", description="GCS URI for agent avatar image")
    objective: str = Field(..., description="Agent's objective")
    instructions: str = Field(..., description="Agent's instructions")
    constraints: str = Field(..., description="Agent's constraints")
    context: str = Field(..., description="Agent's context")
    created_at: datetime = Field(..., description="When the agent was created")
    owner_id: int | None = Field(None, description="Owner user ID (None means global)")
    is_global: bool = Field(default=True, description="Whether this is a global agent")


class DeleteAgentResponse(BaseModel):
    """Response model for agent deletion.

    Attributes:
        message: Success message
    """

    message: str = Field(..., description="Success message")
