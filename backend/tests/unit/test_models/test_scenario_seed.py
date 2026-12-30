"""Unit tests for scenario seed data loading."""

from pathlib import Path
from unittest.mock import patch

import pytest
from yaml import safe_dump

from app.seed_data.scenario_seed_data import load_scenario_data


def _write_scenario_yaml(tmp_path: Path, entries: list[dict[str, object]]) -> Path:
    """Write a temporary scenario YAML file for seed loader tests."""
    yaml_path = tmp_path / "scenario_data.yaml"
    yaml_path.write_text(safe_dump(entries), encoding="utf-8")
    return yaml_path


@pytest.mark.unit
class TestScenarioSeedData:
    """Tests for loading default scenario seed data."""

    def test_seeded_scenarios_enable_whiteboard_by_default(self):
        """All repository seed scenarios should load with whiteboard_enabled=True."""
        scenarios = load_scenario_data()
        assert len(scenarios) >= 2
        assert all(s.whiteboard_enabled is True for s in scenarios)
        assert all(bool((s.representation_rules or "").strip()) for s in scenarios)

    def test_loader_defaults_whiteboard_enabled_to_true_when_omitted(self, tmp_path: Path):
        """YAML entries without whiteboard_enabled should default to True."""
        yaml_path = _write_scenario_yaml(
            tmp_path,
            [
                {
                    "name": "Implicit Default",
                    "description": "desc",
                    "overview": "overview",
                    "system_instructions": "instr",
                    "initial_prompt": "hi",
                }
            ],
        )
        with patch("app.seed_data.scenario_seed_data.SCENARIO_DATA_PATH", yaml_path):
            scenarios = load_scenario_data()
        assert len(scenarios) == 1
        assert scenarios[0].whiteboard_enabled is True

    def test_loader_respects_explicit_whiteboard_disabled(self, tmp_path: Path):
        """YAML entries explicitly setting whiteboard_enabled=False should stay False."""
        yaml_path = _write_scenario_yaml(
            tmp_path,
            [
                {
                    "name": "Explicitly Off",
                    "description": "desc",
                    "overview": "overview",
                    "system_instructions": "instr",
                    "initial_prompt": "hi",
                    "whiteboard_enabled": False,
                }
            ],
        )
        with patch("app.seed_data.scenario_seed_data.SCENARIO_DATA_PATH", yaml_path):
            scenarios = load_scenario_data()
        assert len(scenarios) == 1
        assert scenarios[0].whiteboard_enabled is False
