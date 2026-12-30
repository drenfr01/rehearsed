"""Unit tests for agent personality and agent seed data reconciliation."""

from unittest.mock import patch

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from app.models.agent import Agent, AgentPersonality
from app.models.scenario import Scenario
from app.models.user import User
from app.seed_data.agent_personality_seed_data import (
    AGENT_PERSONALITY_DATA,
    seed_agent_personality_data,
)
from app.seed_data.agent_seed_data import seed_agent_data
from app.seed_data.agent_voice_seed_data import seed_agent_voice_data
from app.seed_data.scenario_seed_data import seed_scenario_data

EXPECTED_NAMES = {
    "Receiving (Hesitant, Answer-Seeking)",
    "Reacting (Teacher-Directed, Procedural)",
    "Interacting (Active, Peer-Aware)",
    "Belonging (Visible Thinker, Peer-Builder)",
}


def _make_engine():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    return engine


def _seed_all_agent_deps(engine) -> None:
    with (
        patch("app.seed_data.scenario_seed_data.database_service") as mock_scenario_db,
        patch("app.seed_data.agent_voice_seed_data.database_service") as mock_voice_db,
        patch("app.seed_data.agent_personality_seed_data.database_service") as mock_pers_db,
        patch("app.seed_data.agent_seed_data.database_service") as mock_agent_db,
    ):
        mock_scenario_db.engine = engine
        mock_voice_db.engine = engine
        mock_pers_db.engine = engine
        mock_agent_db.engine = engine
        seed_scenario_data()
        seed_agent_voice_data()
        seed_agent_personality_data()
        seed_agent_data()


@pytest.mark.unit
class TestAgentPersonalitySeedData:
    """Tests for seeding and reconciling global student personalities."""

    def test_seeds_four_global_personalities(self):
        engine = _make_engine()
        with patch("app.seed_data.agent_personality_seed_data.database_service") as mock_db:
            mock_db.engine = engine
            seed_agent_personality_data()

        with Session(engine) as session:
            rows = session.exec(select(AgentPersonality)).all()
            assert len(rows) == 4
            assert {r.name for r in rows} == EXPECTED_NAMES
            assert {d["name"] for d in AGENT_PERSONALITY_DATA} == EXPECTED_NAMES
            for row in rows:
                assert row.owner_id is None
                assert "**Baseline Disposition**" in row.personality_description
                assert "**Do's and Don'ts**" in row.personality_description
                assert "**Few-Shot Examples**" in row.personality_description

    def test_upserts_new_personalities_and_updates_changed_descriptions(self):
        engine = _make_engine()
        with Session(engine) as session:
            owner = User(email="teacher@example.com", hashed_password="pw")
            session.add(owner)
            session.flush()
            session.add(
                AgentPersonality(
                    name="Receiving (Hesitant, Answer-Seeking)",
                    personality_description="Outdated description",
                    owner_id=None,
                )
            )
            session.add(
                AgentPersonality(
                    name="Custom Teacher Personality",
                    personality_description="Keep my custom prompt.",
                    owner_id=owner.id,
                )
            )
            session.commit()

        with patch("app.seed_data.agent_personality_seed_data.database_service") as mock_db:
            mock_db.engine = engine
            seed_agent_personality_data()

        with Session(engine) as session:
            globals_by_name = {
                p.name: p
                for p in session.exec(select(AgentPersonality).where(AgentPersonality.owner_id == None)).all()  # noqa: E711
            }
            assert set(globals_by_name) == EXPECTED_NAMES
            assert (
                "**Baseline Disposition**"
                in globals_by_name["Receiving (Hesitant, Answer-Seeking)"].personality_description
            )

            custom = session.exec(
                select(AgentPersonality).where(AgentPersonality.name == "Custom Teacher Personality")
            ).first()
            assert custom is not None
            assert custom.personality_description == "Keep my custom prompt."

    def test_seed_agents_cover_all_personalities_without_scenario_duplicates(self):
        engine = _make_engine()
        _seed_all_agent_deps(engine)

        with Session(engine) as session:
            agents = session.exec(select(Agent)).all()
            assert len(agents) == 6
            pers_by_id = {p.id: p.name for p in session.exec(select(AgentPersonality)).all()}
            scenarios_by_id = {s.id: s.name for s in session.exec(select(Scenario)).all()}

            by_scenario: dict[str, list[str]] = {}
            all_used: set[str] = set()
            for agent in agents:
                pname = pers_by_id[agent.agent_personality_id]
                sname = scenarios_by_id[agent.scenario_id]
                by_scenario.setdefault(sname, []).append(pname)
                all_used.add(pname)

            assert all_used == EXPECTED_NAMES
            for sname, assigned in by_scenario.items():
                assert len(assigned) == len(set(assigned)), f"Duplicate personality in {sname}: {assigned}"

    def test_migrates_legacy_default_personality_agents_and_prunes_unused_legacy_row(self):
        engine = _make_engine()
        _seed_all_agent_deps(engine)

        # Simulate a legacy database where all global agents point to "Default Student Personality"
        # except one that an admin customized.
        with Session(engine) as session:
            legacy = AgentPersonality(
                name="Default Student Personality",
                personality_description="A typical 8th-grade student personality",
                owner_id=None,
            )
            custom_global = AgentPersonality(
                name="Admin Custom Global",
                personality_description="Custom personality chosen by an admin.",
                owner_id=None,
            )
            session.add_all([legacy, custom_global])
            session.flush()

            for agent in session.exec(select(Agent)).all():
                if agent.id == "student_1_ash":
                    agent.agent_personality_id = custom_global.id
                else:
                    agent.agent_personality_id = legacy.id
                session.add(agent)
            session.commit()

        from app.seed_data.agent_personality_seed_data import prune_legacy_agent_personalities

        with (
            patch("app.seed_data.agent_personality_seed_data.database_service") as mock_pers_db,
            patch("app.seed_data.agent_seed_data.database_service") as mock_agent_db,
        ):
            mock_pers_db.engine = engine
            mock_agent_db.engine = engine
            seed_agent_personality_data()
            seed_agent_data()
            prune_legacy_agent_personalities()

        with Session(engine) as session:
            pers_by_id = {p.id: p.name for p in session.exec(select(AgentPersonality)).all()}
            assert "Default Student Personality" not in set(pers_by_id.values())
            assert "Admin Custom Global" in set(pers_by_id.values())

            agents_by_id = {a.id: a for a in session.exec(select(Agent)).all()}
            assert pers_by_id[agents_by_id["student_1_ash"].agent_personality_id] == "Admin Custom Global"
            for aid, agent in agents_by_id.items():
                if aid != "student_1_ash":
                    assert pers_by_id[agent.agent_personality_id] in EXPECTED_NAMES

    def test_retains_legacy_personality_if_user_agent_still_references_it(self):
        engine = _make_engine()
        _seed_all_agent_deps(engine)

        with Session(engine) as session:
            owner = User(email="user@example.com", hashed_password="pw")
            legacy = AgentPersonality(
                name="Default Student Personality",
                personality_description="A typical 8th-grade student personality",
                owner_id=None,
            )
            scenario = session.exec(select(Scenario)).first()
            assert scenario is not None
            session.add_all([owner, legacy])
            session.flush()
            session.add(
                Agent(
                    id="user_custom_student",
                    name="Custom Student",
                    scenario_id=scenario.id,
                    agent_personality_id=legacy.id,
                    owner_id=owner.id,
                )
            )
            session.commit()

        from app.seed_data.agent_personality_seed_data import prune_legacy_agent_personalities

        with patch("app.seed_data.agent_personality_seed_data.database_service") as mock_pers_db:
            mock_pers_db.engine = engine
            prune_legacy_agent_personalities()

        with Session(engine) as session:
            legacy_row = session.exec(
                select(AgentPersonality).where(AgentPersonality.name == "Default Student Personality")
            ).first()
            assert legacy_row is not None
