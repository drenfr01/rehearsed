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
        assert action_props["item_count"]["minimum"] == 0
        assert action_props["item_count"]["maximum"] == 50
        assert "add_box" in action_props["action"]["enum"]
        assert "add_text_note" in action_props["action"]["enum"]
        assert "add_array" in action_props["action"]["enum"]
        assert "add_number_line" in action_props["action"]["enum"]
        assert action_props["rows"]["minimum"] == 1
        assert action_props["cols"]["maximum"] == 12
        assert action_props["marked_values"]["type"] == "array"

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

    def test_label_element_clears_missing_labels_imperfection(self) -> None:
        initial = [
            {
                "id": "el_s1",
                "kind": "equal_groups",
                "created_by": "student_vex",
                "params": {"item_count": 3},
                "imperfections": ["missing_labels", "unequal_spacing"],
            }
        ]
        updated = apply_board_ops(
            initial,
            [WhiteboardAction(action=WhiteboardActionType.LABEL_ELEMENT, element_id="el_s1", label="Tank 1")],
            actor_id="teacher",
            turn_index=2,
        )
        assert updated[0]["params"]["label"] == "Tank 1"
        assert updated[0]["imperfections"] == ["unequal_spacing"]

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


@pytest.mark.unit
class TestPydanticInvariantsAndEdgeCases:
    """Verify Pydantic boundary invariants, sequential ID rules, reducer caps, and narrator edges."""

    def test_whiteboard_action_enforces_required_fields_and_finite_floats(self) -> None:
        from pydantic import ValidationError

        with pytest.raises(ValidationError, match="item_count"):
            WhiteboardAction(action=WhiteboardActionType.ADD_GROUP)

        with pytest.raises(ValidationError, match="slope"):
            WhiteboardAction(action=WhiteboardActionType.PLOT_LINEAR_EQUATION, y_intercept=1.0)

        with pytest.raises(ValidationError, match="y_intercept"):
            WhiteboardAction(action=WhiteboardActionType.PLOT_LINEAR_EQUATION, slope=2.0)

        with pytest.raises(ValidationError):
            WhiteboardAction(action=WhiteboardActionType.PLOT_LINEAR_EQUATION, slope=float("nan"), y_intercept=0.0)

        with pytest.raises(ValidationError):
            WhiteboardAction(action=WhiteboardActionType.PLOT_LINEAR_EQUATION, slope=1.0, y_intercept=float("inf"))

    def test_freehand_stroke_normalizes_points_on_construction(self) -> None:
        from app.core.whiteboard.schemas import FreehandStroke

        stroke = FreehandStroke(id="s1", points=[float(i) for i in range(MAX_POINTS_PER_STROKE + 15)])
        assert len(stroke.points) <= MAX_POINTS_PER_STROKE
        assert len(stroke.points) % 2 == 0

        odd_stroke = FreehandStroke(id="s2", points=[1.0, 2.0, 3.0])
        assert odd_stroke.points == [1.0, 2.0]

    def test_session_turn_request_decodes_snapshot_and_audio_via_pydantic(self) -> None:
        import base64

        from pydantic import ValidationError

        from app.schemas.simulation import SessionTurnRequest

        img_b64 = base64.b64encode(b"img-bytes").decode("ascii")
        req = SessionTurnRequest.model_validate(
            {
                "turn_id": "t1",
                "teacher_text": "Look here",
                "snapshot_base64": img_b64,
                "snapshot_mime_type": "IMAGE/WEBP",
            }
        )
        assert req.snapshot_base64 == b"img-bytes"
        assert req.snapshot_mime_type == "image/webp"

        blank_snap = SessionTurnRequest.model_validate(
            {"turn_id": "t2", "teacher_text": "Hi", "snapshot_base64": "   "}
        )
        assert blank_snap.snapshot_base64 is None

        audio_b64 = base64.b64encode(b"audio-bytes").decode("ascii")
        audio_req = SessionTurnRequest.model_validate({"turn_id": "t3", "audio_base64": audio_b64})
        assert audio_req.audio_base64 == b"audio-bytes"

        with pytest.raises(ValidationError):
            SessionTurnRequest.model_validate(
                {
                    "turn_id": "t4",
                    "teacher_text": "Hi",
                    "snapshot_base64": img_b64,
                    "snapshot_mime_type": "image/svg+xml",
                }
            )

        with pytest.raises(ValidationError):
            SessionTurnRequest.model_validate({"turn_id": "t5", "audio_base64": "!!!not-base64!!!"})

    def test_validator_tracks_same_turn_create_erase_clear_and_focus(self) -> None:
        create_then_focus = json.dumps(
            {
                "dialogue": "Added and highlighted Tank 2.",
                "whiteboard_actions": [
                    {"action": "add_group", "element_id": "el_new", "item_count": 4, "label": "Tank 2"},
                    {"action": "highlight", "element_id": "el_new"},
                ],
                "focused_element_id": "el_new",
            }
        )
        ok = validate_student_whiteboard_output(create_then_focus, set())
        assert ok.ok is True

        erase_then_focus = json.dumps(
            {
                "dialogue": "Erased Tank 1.",
                "whiteboard_actions": [{"action": "erase", "element_id": "el_1"}],
                "focused_element_id": "el_1",
            }
        )
        bad_focus = validate_student_whiteboard_output(erase_then_focus, {"el_1"})
        assert bad_focus.ok is False
        assert any("focused_element_id" in e for e in bad_focus.errors)

        clear_then_update = json.dumps(
            {
                "dialogue": "Cleared then tried updating.",
                "whiteboard_actions": [
                    {"action": "clear_board"},
                    {"action": "label_element", "element_id": "el_1", "label": "Ghost"},
                ],
            }
        )
        bad_after_clear = validate_student_whiteboard_output(clear_then_update, {"el_1"})
        assert bad_after_clear.ok is False

        whitespace_dialogue = json.dumps({"dialogue": "   ", "whiteboard_actions": []})
        assert validate_student_whiteboard_output(whitespace_dialogue, set()).ok is False

    def test_extract_fallback_dialogue_handles_escaped_quotes_and_missing_dialogue_json(self) -> None:
        escaped = '{"dialogue": "She said \\"3 fish\\"!", "whiteboard_actions": [BROKEN'
        assert extract_fallback_dialogue(escaped) == 'She said "3 fish"!'
        assert "sketching" in extract_fallback_dialogue('{"whiteboard_actions": []}')

    def test_apply_board_ops_enforces_caps_and_avoids_auto_id_collisions(self) -> None:
        from app.core.whiteboard.schemas import MAX_ACTIONS_PER_TURN, MAX_BOARD_ELEMENTS

        # Auto-ID avoids existing el_group_1 / el_group_2
        existing = [
            {"id": "el_group_1", "kind": "equal_groups", "params": {"item_count": 2}},
            {"id": "el_group_2", "kind": "equal_groups", "params": {"item_count": 2}},
        ]
        result = apply_board_ops(
            existing,
            [WhiteboardAction(action=WhiteboardActionType.ADD_GROUP, item_count=3)],
            actor_id="teacher",
            turn_index=1,
        )
        assert result[-1]["id"] == "el_group_3"

        # Action cap per turn
        many_ops = [
            WhiteboardAction(action=WhiteboardActionType.ADD_GROUP, item_count=1)
            for _ in range(MAX_ACTIONS_PER_TURN + 5)
        ]
        capped_turn = apply_board_ops([], many_ops, actor_id="teacher", turn_index=1)
        assert len(capped_turn) == MAX_ACTIONS_PER_TURN

        # Total board elements cap
        full_board = [
            {"id": f"el_{i}", "kind": "equal_groups", "params": {"item_count": 1}} for i in range(MAX_BOARD_ELEMENTS)
        ]
        capped_board = apply_board_ops(
            full_board,
            [WhiteboardAction(action=WhiteboardActionType.ADD_GROUP, item_count=2)],
            actor_id="teacher",
            turn_index=2,
        )
        assert len(capped_board) == MAX_BOARD_ELEMENTS

    def test_narrate_board_covers_empty_coordinate_plane_and_missing_focus(self) -> None:
        assert narrate_board([]) == "Board has no structured elements yet."
        line_text = narrate_board(
            [
                {
                    "id": "el_line_1",
                    "kind": "coordinate_plane",
                    "created_by": "teacher",
                    "params": {"slope": 2, "y_intercept": -3, "label": "Line A"},
                }
            ],
            focused_element_id="el_other",
        )
        assert "y = 2x + -3" in line_text
        assert "Teacher focused element 'el_other'." in line_text

        student_focus = narrate_board(
            [
                {
                    "id": "el_tank_1",
                    "kind": "equal_groups",
                    "created_by": "student_maya",
                    "params": {"item_count": 3, "label": "Tank 1"},
                }
            ],
            focused_element_id="el_tank_1",
            focused_by="student",
        )
        assert "focused by student this turn" in student_focus
        assert "pinned by teacher" not in student_focus

        student_missing = narrate_board([], focused_element_id="el_gone", focused_by="student")
        assert "Student focused element 'el_gone'." in student_missing
        assert "Teacher focused" not in student_missing

    def test_empty_group_and_new_primitives_schema_reducer_and_validation(self) -> None:
        from pydantic import ValidationError

        empty_group = WhiteboardAction(action=WhiteboardActionType.ADD_GROUP, element_id="el_empty", item_count=0)
        box = WhiteboardAction(action=WhiteboardActionType.ADD_BOX, element_id="el_b1", label="Container")
        note = WhiteboardAction(
            action=WhiteboardActionType.ADD_TEXT_NOTE,
            element_id="el_n1",
            text="3 × 4 = 12",
            label="Fact",
        )
        grid = WhiteboardAction(
            action=WhiteboardActionType.ADD_ARRAY,
            element_id="el_a1",
            rows=3,
            cols=4,
            label="Area",
        )
        nline = WhiteboardAction(
            action=WhiteboardActionType.ADD_NUMBER_LINE,
            element_id="el_nl1",
            min_value=0.0,
            max_value=10.0,
            marked_values=[2.5, 5.0],
            label="Steps",
        )

        with pytest.raises(ValidationError):
            WhiteboardAction(action=WhiteboardActionType.ADD_GROUP, item_count=-1)
        with pytest.raises(ValidationError):
            WhiteboardAction(action=WhiteboardActionType.ADD_TEXT_NOTE, text="   ")
        with pytest.raises(ValidationError):
            WhiteboardAction(action=WhiteboardActionType.ADD_ARRAY, rows=3)
        with pytest.raises(ValidationError):
            WhiteboardAction(action=WhiteboardActionType.ADD_NUMBER_LINE, min_value=5.0, max_value=5.0)
        with pytest.raises(ValidationError):
            WhiteboardAction(action=WhiteboardActionType.ADD_NUMBER_LINE, min_value=10.0, max_value=0.0)

        state = apply_board_ops([], [empty_group, box, note, grid, nline], actor_id="student_maya", turn_index=1)
        kinds = [el["kind"] for el in state]
        assert kinds == ["equal_groups", "box", "text_note", "array", "number_line"]
        assert state[0]["params"]["item_count"] == 0
        assert state[2]["params"]["text"] == "3 × 4 = 12"
        assert state[3]["params"]["rows"] == 3 and state[3]["params"]["cols"] == 4
        assert state[4]["params"]["marked_values"] == [2.5, 5.0]

        auto_state = apply_board_ops(
            [],
            [
                WhiteboardAction(action=WhiteboardActionType.ADD_BOX),
                WhiteboardAction(action=WhiteboardActionType.ADD_TEXT_NOTE, text="Hi"),
                WhiteboardAction(action=WhiteboardActionType.ADD_ARRAY, rows=2, cols=2),
                WhiteboardAction(action=WhiteboardActionType.ADD_NUMBER_LINE, min_value=0, max_value=5),
            ],
            actor_id="teacher",
            turn_index=2,
        )
        assert [el["id"] for el in auto_state] == ["el_box_1", "el_note_2", "el_array_3", "el_nline_4"]

        updated = apply_board_ops(
            state,
            [
                WhiteboardAction(
                    action=WhiteboardActionType.UPDATE_ELEMENT,
                    element_id="el_a1",
                    rows=2,
                    cols=6,
                ),
                WhiteboardAction(
                    action=WhiteboardActionType.UPDATE_ELEMENT,
                    element_id="el_n1",
                    text="2 × 6 = 12",
                ),
                WhiteboardAction(
                    action=WhiteboardActionType.UPDATE_ELEMENT,
                    element_id="el_nl1",
                    marked_values=[3.0, 6.0],
                ),
            ],
            actor_id="teacher",
            turn_index=3,
        )
        assert updated[2]["params"]["text"] == "2 × 6 = 12"
        assert updated[3]["params"]["rows"] == 2 and updated[3]["params"]["cols"] == 6
        assert updated[4]["params"]["marked_values"] == [3.0, 6.0]

        narration = narrate_board(updated)
        assert "0 items" in narration
        assert "box 'Container' (el_b1)" in narration
        assert "2 × 6 = 12" in narration
        assert "2x6 (12 cells)" in narration
        assert "number line 'Steps' (el_nl1) from 0 to 10" in narration
        assert "3, 6" in narration

        same_turn = json.dumps(
            {
                "dialogue": "Added a box and highlighted it.",
                "whiteboard_actions": [
                    {"action": "add_box", "element_id": "el_new_box", "label": "Tank"},
                    {"action": "highlight", "element_id": "el_new_box"},
                ],
                "focused_element_id": "el_new_box",
            }
        )
        assert validate_student_whiteboard_output(same_turn, set()).ok is True


@pytest.mark.unit
class TestWhiteboardSketchCore:
    """Verify sketch DSL schemas, turn schema contract, reducer, validation, and narration."""

    def test_compiled_sketch_validates_all_shape_kinds_and_clamps_polyline_points(self) -> None:
        from pydantic import ValidationError

        from app.core.whiteboard import (
            MAX_SKETCH_POLYLINE_POINTS,
            MAX_SKETCH_SHAPES,
            MAX_SKETCH_TEXT_LENGTH,
            CompiledSketch,
            SketchFillStyle,
            SketchPolyline,
            SketchRect,
            build_sketch_response_schema,
        )

        compiled = CompiledSketch.model_validate(
            {
                "shapes": [
                    {"kind": "rect", "x": 10, "y": 20, "w": 60, "h": 30, "fill": "hachure"},
                    {"kind": "ellipse", "cx": 50, "cy": 50, "rx": 10, "ry": 15},
                    {"kind": "line", "x1": 0, "y1": 0, "x2": 100, "y2": 100, "dashed": True},
                    {"kind": "arrow", "x1": 10, "y1": 50, "x2": 90, "y2": 50},
                    {"kind": "polyline", "points": [[-5, 20], [50, 120], [90, 20]], "smooth": True},
                    {"kind": "arc", "cx": 50, "cy": 50, "r": 30, "start_deg": 0, "end_deg": 90, "closed_wedge": True},
                    {"kind": "text", "x": 50, "y": 85, "text": "1/3", "size": "lg"},
                ]
            }
        )
        assert len(compiled.shapes) == 7
        assert isinstance(compiled.shapes[0], SketchRect)
        assert compiled.shapes[0].fill == SketchFillStyle.HACHURE
        # Polyline points are clamped to [0, 100]
        assert isinstance(compiled.shapes[4], SketchPolyline)
        assert compiled.shapes[4].points == [(0.0, 20.0), (50.0, 100.0), (90.0, 20.0)]

        with pytest.raises(ValidationError):
            CompiledSketch.model_validate({"shapes": []})
        with pytest.raises(ValidationError):
            CompiledSketch.model_validate({"shapes": [{"kind": "rect", "x": 10, "y": 20, "w": 0, "h": 10}]})
        with pytest.raises(ValidationError, match="end_deg"):
            CompiledSketch.model_validate(
                {"shapes": [{"kind": "arc", "cx": 50, "cy": 50, "r": 20, "start_deg": 90, "end_deg": 90}]}
            )

        schema = build_sketch_response_schema()
        serialized = json.dumps(schema)
        for forbidden in ("$defs", "$ref", "prefixItems", "exclusiveMinimum", '"title"', '"default"'):
            assert forbidden not in serialized
        shapes_schema = schema["properties"]["shapes"]
        assert shapes_schema["minItems"] == 1
        assert shapes_schema["maxItems"] == MAX_SKETCH_SHAPES
        variants = shapes_schema["items"]["anyOf"]
        by_kind = {v["properties"]["kind"]["enum"][0]: v for v in variants}
        assert set(by_kind) == {"rect", "ellipse", "line", "arrow", "polyline", "arc", "text"}
        assert all("kind" in v["required"] for v in variants)
        assert by_kind["rect"]["properties"]["x"]["minimum"] == 0.0
        assert by_kind["rect"]["properties"]["x"]["maximum"] == 100.0
        assert by_kind["rect"]["properties"]["w"]["minimum"] > 0.0
        assert by_kind["polyline"]["properties"]["points"]["maxItems"] == MAX_SKETCH_POLYLINE_POINTS
        assert by_kind["polyline"]["properties"]["points"]["items"]["minItems"] == 2
        assert by_kind["polyline"]["properties"]["points"]["items"]["maxItems"] == 2
        assert by_kind["text"]["properties"]["text"]["maxLength"] == MAX_SKETCH_TEXT_LENGTH

    def test_turn_schema_exposes_sketch_intent_without_raw_shapes(self) -> None:
        schema = build_turn_response_schema(["el_sketch_1"])
        action_props = schema["properties"]["whiteboard_actions"]["items"]["properties"]
        assert "add_sketch" in action_props["action"]["enum"]
        assert "update_sketch" in action_props["action"]["enum"]
        assert "intent" in action_props
        assert "shapes" not in action_props

    def test_sketch_actions_validation_reducer_and_narration(self) -> None:
        from pydantic import ValidationError

        with pytest.raises(ValidationError, match="intent"):
            WhiteboardAction(action=WhiteboardActionType.ADD_SKETCH, intent="   ")
        with pytest.raises(ValidationError, match="intent"):
            WhiteboardAction(action=WhiteboardActionType.UPDATE_SKETCH, element_id="el_sketch_1")

        # Tier-1 validator allows add_sketch and rejects update_sketch on unknown element_id
        ok_turn = json.dumps(
            {
                "dialogue": "Here is my fraction bar.",
                "whiteboard_actions": [
                    {
                        "action": "add_sketch",
                        "element_id": "el_s1",
                        "label": "1/3 Bar",
                        "intent": "Fraction bar split into 3 unequal parts with 1 shaded",
                    }
                ],
                "focused_element_id": "el_s1",
            }
        )
        assert validate_student_whiteboard_output(ok_turn, set()).ok is True

        bad_update = json.dumps(
            {
                "dialogue": "Fixing my sketch.",
                "whiteboard_actions": [
                    {
                        "action": "update_sketch",
                        "element_id": "el_missing",
                        "intent": "Make the 3 parts equal",
                    }
                ],
            }
        )
        res = validate_student_whiteboard_output(bad_update, set())
        assert res.ok is False
        assert any("unknown target" in e for e in res.errors)

        # Reducer stores compiled shapes & intent, and update_sketch replaces them cleanly
        add_op = WhiteboardAction.model_validate(
            {
                "action": "add_sketch",
                "label": "1/3 Bar",
                "intent": "Fraction bar with 3 unequal parts",
                "shapes": [{"kind": "rect", "x": 10, "y": 30, "w": 80, "h": 30, "fill": "hachure"}],
            }
        )
        state = apply_board_ops([], [add_op], actor_id="student_maya", turn_index=1)
        assert len(state) == 1
        assert state[0]["id"] == "el_sketch_1"
        assert state[0]["kind"] == "sketch"
        assert state[0]["params"]["intent"] == "Fraction bar with 3 unequal parts"
        assert len(state[0]["params"]["shapes"]) == 1

        update_op = WhiteboardAction.model_validate(
            {
                "action": "update_sketch",
                "element_id": "el_sketch_1",
                "label": "Equal Thirds",
                "intent": "Fraction bar with 3 equal parts",
                "shapes": [
                    {"kind": "rect", "x": 10, "y": 30, "w": 80, "h": 30, "fill": "none"},
                    {"kind": "line", "x1": 36.7, "y1": 30, "x2": 36.7, "y2": 60},
                ],
            }
        )
        updated = apply_board_ops(state, [update_op], actor_id="student_maya", turn_index=2)
        assert updated[0]["params"]["label"] == "Equal Thirds"
        assert updated[0]["params"]["intent"] == "Fraction bar with 3 equal parts"
        assert len(updated[0]["params"]["shapes"]) == 2
        assert updated[0]["last_modified_at_turn"] == 2

        narration = narrate_board(updated)
        assert "sketch 'Equal Thirds' (el_sketch_1)" in narration
        assert "Fraction bar with 3 equal parts" in narration

        # update_sketch targeting a non-sketch element must not corrupt its params
        group_state = apply_board_ops(
            [],
            [
                WhiteboardAction(
                    action=WhiteboardActionType.ADD_GROUP, element_id="el_g1", item_count=3, label="Tank 1"
                )
            ],
            actor_id="teacher",
            turn_index=1,
        )
        after_bad_sketch_update = apply_board_ops(
            group_state,
            [
                WhiteboardAction.model_validate(
                    {
                        "action": "update_sketch",
                        "element_id": "el_g1",
                        "intent": "Try overwriting group",
                        "shapes": [{"kind": "rect", "x": 10, "y": 20, "w": 30, "h": 30}],
                    }
                )
            ],
            actor_id="student_maya",
            turn_index=2,
        )
        assert after_bad_sketch_update[0]["kind"] == "equal_groups"
        assert "shapes" not in after_bad_sketch_update[0]["params"]
        assert "intent" not in after_bad_sketch_update[0]["params"]
