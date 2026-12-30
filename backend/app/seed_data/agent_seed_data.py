"""Agent seed data loading and idempotent database reconciliation."""

from pathlib import Path

from sqlmodel import Session, col, select
from yaml import safe_load

from app.models.agent import Agent, AgentPersonality, AgentVoice
from app.models.scenario import Scenario
from app.seed_data.agent_personality_seed_data import LEGACY_PERSONALITY_NAMES
from app.services.database import database_service

_AGENT_DATA_PATH = Path(__file__).resolve().parent / "agent_data.yaml"


def _build_personality_lookup(session: Session) -> dict[str, int]:
    """Build a name-to-id map of global agent personalities."""
    personalities = session.exec(select(AgentPersonality).where(col(AgentPersonality.owner_id).is_(None))).all()
    return {p.name: p.id for p in personalities if p.id is not None}


def _resolve_required_id(lookup: dict[str, int], name: str, label: str, hint: str) -> int:
    """Return the referenced entity ID or raise a clear seeding error."""
    entity_id = lookup.get(name)
    if entity_id is None:
        raise ValueError(f"{label} '{name}' not found. Make sure {hint} are seeded first.")
    return entity_id


def _build_agent(
    agent_data: dict[str, str],
    scenario_ids: dict[str, int],
    personality_ids: dict[str, int],
    voice_ids: dict[str, int],
) -> Agent:
    """Construct an Agent ORM model from a parsed YAML seed entry."""
    scenario_id = _resolve_required_id(scenario_ids, agent_data["scenario_name"], "Scenario", "scenarios")
    personality_id = _resolve_required_id(
        personality_ids,
        agent_data["agent_personality_name"],
        "AgentPersonality",
        "personalities",
    )
    voice_name = agent_data.get("voice_name", "")
    voice_id = _resolve_required_id(voice_ids, voice_name, "AgentVoice", "voices") if voice_name else None

    return Agent(
        id=agent_data["id"],
        name=agent_data["name"],
        scenario_id=scenario_id,
        voice_id=voice_id,
        display_text_color=agent_data["display_text_color"],
        avatar_gcs_uri=agent_data.get("avatar_gcs_uri", ""),
        objective=agent_data["objective"],
        instructions=agent_data["instructions"],
        constraints=agent_data["constraints"],
        context=agent_data["context"],
        agent_personality_id=personality_id,
    )


def load_agent_data(session: Session) -> list[Agent]:
    """Load seeded agent models from YAML using database lookups by name."""
    with _AGENT_DATA_PATH.open(encoding="utf-8") as handle:
        agent_data_yaml: list[dict[str, str]] = safe_load(handle)

    scenario_ids = {s.name: s.id for s in session.exec(select(Scenario)).all() if s.id is not None}
    personality_ids = _build_personality_lookup(session)
    voice_ids = {v.voice_name: v.id for v in session.exec(select(AgentVoice)).all() if v.id is not None}
    return [_build_agent(entry, scenario_ids, personality_ids, voice_ids) for entry in agent_data_yaml]


def _reconcile_legacy_personalities(
    session: Session,
    existing_by_id: dict[str, Agent],
    seeded_agents: list[Agent],
) -> None:
    """Reassign global agents still referencing retired legacy personalities."""
    legacy_ids = {
        p.id
        for p in session.exec(
            select(AgentPersonality).where(
                col(AgentPersonality.owner_id).is_(None),
                col(AgentPersonality.name).in_(LEGACY_PERSONALITY_NAMES),
            )
        ).all()
        if p.id is not None
    }
    if not legacy_ids:
        return

    for seeded in seeded_agents:
        existing = existing_by_id.get(seeded.id)
        if existing is None or existing.owner_id is not None:
            continue
        if existing.agent_personality_id in legacy_ids:
            existing.agent_personality_id = seeded.agent_personality_id
            session.add(existing)


def seed_agent_data() -> None:
    """Insert missing global agents and migrate any still using legacy personalities."""
    with Session(database_service.engine) as session:
        seeded_agents = load_agent_data(session)
        existing_by_id = {agent.id: agent for agent in session.exec(select(Agent)).all()}
        for seeded in seeded_agents:
            if seeded.id not in existing_by_id:
                session.add(seeded)
        _reconcile_legacy_personalities(session, existing_by_id, seeded_agents)
        session.commit()
