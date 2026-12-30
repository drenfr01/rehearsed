"""Unit tests for whiteboard schemas, reducer, validators, BoardNarrator, and artifacts."""

import json
from unittest.mock import AsyncMock

import pytest
from google.adk.artifacts import InMemoryArtifactService

from app.core.whiteboard import (
    MAX_FREEHAND_STROKES,
    MAX_POINTS_PER_STROKE,
    WhiteboardAction,
    WhiteboardActionType,
    WhiteboardImperfectionFlag,
    apply_board_ops,
    build_turn_response_schema,
    canonical_artifact_filename,
    check_pedagogical_alignment,
    extract_fallback_dialogue,
    load_whiteboard_snapshot,
    narrate_board,
    save_whiteboard_snapshot,
    simplify_freehand_strokes,
    validate_student_whiteboard_output,
)


@pytest.mark.unit
class TestWhiteboardSchemaAndReducer:
    """Verify constrained schema generation, deterministic reducer, and stroke caps."""

    def test_response_schema_orders_dialogue_first_without_internal_reasoning(self) -> None:
        schema = build_turn_response_schema(["el_tank_1", "el_tank_2", "el_tank_1"])
        prop_keys = list(schema["properties"].keys())
        assert prop_keys[0] == "dialogue"
        assert "internal_reasoning" not in schema["properties"]
        assert schema["properties"]["focused_element_id"]["enum"] == ["el_tank_1", "el_tank_2"]
        action_props = schema["properties"]["whiteboard_actions"]["items"]["properties"]
        assert action_props["item_count"]["minimum"] == 1
        assert action_props["item_count"]["maximum"] == 50

    def test_apply_board_ops_handles_all_actions_and_authorship(self) -> None:
        ops = [
            WhiteboardAction(
                action=WhiteboardActionType.ADD_GROUP,
                element_id="el_t1",
                item_count=3,
                label="Tank 1",
            ),
            WhiteboardAction(
                action=WhiteboardActionType.PLOT_LINEAR_EQUATION,
                element_id="el_l1",
                slope=2.0,
                y_intercept=-1.0,
                label="Line A",
            ),
            WhiteboardAction(action=WhiteboardActionType.LABEL_ELEMENT, element_id="el_t1", label="Group 1"),
            WhiteboardAction(action=WhiteboardActionType.HIGHLIGHT, element_id="el_t1", color="#f59e0b"),
            WhiteboardAction(
                action=WhiteboardActionType.LINK_COLOR,
                element_id="el_t1",
                color="#0ea5e9",
                linked_concept="divisor 3",
            ),
            WhiteboardAction(
                action=WhiteboardActionType.UPDATE_ELEMENT,
                element_id="el_t1",
                item_count=4,
                imperfections=[WhiteboardImperfectionFlag.UNEQUAL_SPACING],
            ),
            WhiteboardAction(action=WhiteboardActionType.NO_CHANGE),
        ]
        state = apply_board_ops([], ops, actor_id="student_vex", turn_index=2)
        assert len(state) == 2
        tank = state[0]
        assert tank["created_by"] == "student_vex"
        assert tank["last_modified_at_turn"] == 2
        assert tank["params"]["item_count"] == 4
        assert tank["params"]["label"] == "Group 1"
        assert tank["params"]["highlighted"] is True
        assert tank["params"]["linked_concept"] == "divisor 3"
        assert tank["imperfections"] == ["unequal_spacing"]

        after_erase = apply_board_ops(
            state,
            [WhiteboardAction(action=WhiteboardActionType.ERASE, element_id="el_l1")],
            actor_id="teacher",
            turn_index=3,
        )
        assert [el["id"] for el in after_erase] == ["el_t1"]

        cleared = apply_board_ops(
            after_erase,
            [WhiteboardAction(action=WhiteboardActionType.CLEAR_BOARD)],
            actor_id="teacher",
            turn_index=4,
        )
        assert cleared == []

    def test_simplify_freehand_strokes_caps_counts_and_keeps_even_pairs(self) -> None:
        raw = [
            {"id": f"s{i}", "color": "#000", "width": 50.0, "points": list(range(MAX_POINTS_PER_STROKE + 51))}
            for i in range(MAX_FREEHAND_STROKES + 10)
        ]
        simplified = simplify_freehand_strokes(raw)
        assert len(simplified) == MAX_FREEHAND_STROKES
        assert simplified[0]["width"] == 24.0
        assert len(simplified[0]["points"]) <= MAX_POINTS_PER_STROKE
        assert len(simplified[0]["points"]) % 2 == 0


@pytest.mark.unit
class TestValidatorsNarratorAndArtifacts:
    """Verify Tier-1/Tier-2 validators, fallback dialogue, narrator, and artifact helpers."""

    def test_tier1_validator_accepts_fenced_json_and_rejects_bad_targets(self) -> None:
        valid_raw = (
            "```json\n"
            + json.dumps(
                {
                    "dialogue": "I highlighted Tank 1.",
                    "whiteboard_actions": [{"action": "highlight", "element_id": "el_tank_1"}],
                    "focused_element_id": "el_tank_1",
                }
            )
            + "\n```"
        )
        ok = validate_student_whiteboard_output(valid_raw, {"el_tank_1"})
        assert ok.ok is True
        assert ok.output is not None
        assert ok.output.dialogue == "I highlighted Tank 1."

        bad_target = json.dumps(
            {
                "dialogue": "Erasing ghost.",
                "whiteboard_actions": [{"action": "erase", "element_id": "el_missing"}],
            }
        )
        err = validate_student_whiteboard_output(bad_target, {"el_tank_1"})
        assert err.ok is False
        assert any("unknown target" in e for e in err.errors)

        bad_bounds = json.dumps(
            {
                "dialogue": "Too many fish.",
                "whiteboard_actions": [{"action": "add_group", "item_count": 99}],
            }
        )
        err_bounds = validate_student_whiteboard_output(bad_bounds, set())
        assert err_bounds.ok is False

    def test_extract_fallback_dialogue_recovers_partial_json_and_plain_text(self) -> None:
        partial = '{"dialogue": "I split 12 fish equally!", "whiteboard_actions": [BROKEN'
        assert extract_fallback_dialogue(partial) == "I split 12 fish equally!"
        assert extract_fallback_dialogue("Plain spoken reply.") == "Plain spoken reply."

    def test_tier2_soft_check_logs_flags_without_dropping_actions(self) -> None:
        raw = json.dumps(
            {
                "dialogue": "I drew a flat line and an unlabeled group.",
                "whiteboard_actions": [
                    {"action": "add_group", "item_count": 5, "imperfections": ["missing_labels"]},
                    {"action": "plot_linear_equation", "slope": 0.0, "y_intercept": 2.0},
                ],
            }
        )
        result = validate_student_whiteboard_output(raw, set())
        assert result.ok and result.output is not None
        flags = check_pedagogical_alignment(
            result.output,
            representation_rules="Label each tank.",
            existing_elements=[{"kind": "equal_groups", "params": {"item_count": 3}}],
        )
        assert "unlabeled_group_added" in flags
        assert "missing_labels_flag_present" in flags
        assert "zero_slope_line" in flags
        assert "unequal_group_sizes_detected" in flags

    def test_board_narrator_separates_state_focus_diff_and_freehand(self) -> None:
        text = narrate_board(
            [
                {
                    "id": "el_tank_1",
                    "kind": "equal_groups",
                    "created_by": "student_ash",
                    "params": {"item_count": 3, "label": "Tank 1", "linked_concept": "divisor 3"},
                }
            ],
            current_turn_diff=[{"action": "highlight", "element_id": "el_tank_1"}],
            focused_element_id="el_tank_1",
            freehand_stroke_count=2,
        )
        assert "Tank 1" in text
        assert "pinned by teacher this turn" in text
        assert "Current turn changes: highlight(el_tank_1)" in text
        assert "Freehand ink strokes present: 2" in text

    async def test_artifact_save_load_and_non_fatal_upload_failure(self) -> None:
        service = InMemoryArtifactService()
        assert canonical_artifact_filename("turn 1/a", "image/webp") == "turn_turn_1_a.webp"

        saved = await save_whiteboard_snapshot(
            service,
            user_id=1,
            run_id="run-1",
            turn_id="t1",
            image_bytes=b"webp-bytes",
            mime_type="image/webp",
        )
        assert saved == "turn_t1.webp"

        loaded = await load_whiteboard_snapshot(service, user_id=1, run_id="run-1", filename=saved)
        assert loaded == (b"webp-bytes", "image/webp")

        broken_service = AsyncMock(spec=InMemoryArtifactService)
        broken_service.save_artifact.side_effect = RuntimeError("GCS offline")
        failed = await save_whiteboard_snapshot(
            broken_service,
            user_id=1,
            run_id="run-1",
            turn_id="t2",
            image_bytes=b"x",
            mime_type="image/webp",
        )
        assert failed is None

    def test_extract_event_messages_unwraps_whiteboard_json_dialogue(self) -> None:
        from google.adk.events import Event
        from google.genai import types

        from app.core.adk.orchestrator import _extract_event_messages

        wb_json = json.dumps(
            {
                "dialogue": "I drew Tank 1 with 3 fish!",
                "whiteboard_actions": [{"action": "add_group", "item_count": 3, "label": "Tank 1"}],
            }
        )
        event = Event(
            author="classroom_student",
            content=types.Content(role="model", parts=[types.Part(text=wb_json)]),
            custom_metadata={"selected_student_id": "student_1_vex"},
        )
        messages = _extract_event_messages(event)
        assert messages == [
            {
                "author": "classroom_student",
                "text": "I drew Tank 1 with 3 fish!",
                "metadata": {"selected_student_id": "student_1_vex"},
            }
        ]

    def test_classroom_history_and_router_unwrap_persisted_whiteboard_json(self) -> None:
        from google.adk.events import Event
        from google.genai import types

        from app.core.adk.classroom_agent import extract_recent_history
        from app.core.adk.prompts import build_classroom_contents

        wb_json = json.dumps(
            {
                "dialogue": "Each tank gets 3 fish.",
                "whiteboard_actions": [{"action": "add_group", "item_count": 3, "label": "Tank 1"}],
            }
        )
        events = [
            Event(author="user", content=types.Content(role="user", parts=[types.Part(text="Show 12 / 4")])),
            Event(
                author="classroom_student",
                content=types.Content(role="model", parts=[types.Part(text=wb_json)]),
                custom_metadata={"selected_student_id": "student_1_vex"},
            ),
            Event(author="user", content=types.Content(role="user", parts=[types.Part(text="Why?")])),
        ]
        recent = extract_recent_history(events, student_names={"student_1_vex": "Vex"})
        assert recent[1].speaker == "Vex"
        assert recent[1].text == "Each tank gets 3 fish."

        contents = build_classroom_contents(
            events,
            selected_student_id="student_2_ash",
            student_names={"student_1_vex": "Vex", "student_2_ash": "Ash"},
        )
        assert contents[1].parts and contents[1].parts[0].text == "[Vex]: Each tank gets 3 fish."

    def test_decode_whiteboard_snapshot_rejects_bad_mime_and_oversize(self) -> None:
        import base64

        from app.services.whiteboard_service import (
            MAX_WHITEBOARD_SNAPSHOT_BYTES,
            SnapshotDecodeError,
            decode_whiteboard_snapshot,
        )

        raw_ok = base64.b64encode(b"ok-bytes").decode("ascii")
        assert decode_whiteboard_snapshot(raw_ok, "IMAGE/WEBP") == (b"ok-bytes", "image/webp")
        assert decode_whiteboard_snapshot(None, "image/webp") == (None, "image/webp")

        with pytest.raises(SnapshotDecodeError, match="Unsupported snapshot MIME"):
            decode_whiteboard_snapshot(raw_ok, "image/svg+xml")

        oversized = base64.b64encode(b"x" * (MAX_WHITEBOARD_SNAPSHOT_BYTES + 1)).decode("ascii")
        with pytest.raises(SnapshotDecodeError, match="2 MB"):
            decode_whiteboard_snapshot(oversized, "image/webp")
