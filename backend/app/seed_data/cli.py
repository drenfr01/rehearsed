"""Idempotent CLI entrypoint for seeding reference data."""

from app.core.logging import logger
from app.seed_data.agent_personality_seed_data import (
    prune_legacy_agent_personalities,
    seed_agent_personality_data,
)
from app.seed_data.agent_seed_data import seed_agent_data
from app.seed_data.agent_voice_seed_data import seed_agent_voice_data
from app.seed_data.avatar_seed_data import seed_avatar_data
from app.seed_data.feedback_seed_data import seed_feedback_data
from app.seed_data.llm_seed_data import seed_llm_data
from app.seed_data.scenario_seed_data import seed_scenario_data


def seed_all() -> None:
    """Run all database seeders in dependency order (idempotent)."""
    logger.info("seed_started")
    seed_scenario_data()
    seed_agent_personality_data()
    seed_agent_voice_data()
    seed_avatar_data()
    seed_agent_data()
    prune_legacy_agent_personalities()
    seed_feedback_data()
    seed_llm_data()
    logger.info("seed_completed")


def main() -> None:
    """CLI entrypoint for `python -m app.seed_data.cli`."""
    seed_all()


if __name__ == "__main__":
    main()
