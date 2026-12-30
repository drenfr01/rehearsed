"""Paired turn-by-turn IRB-safe research export (JSON, CSV, and offline-safe ZIP)."""

import csv
import io
import json
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from google.adk.artifacts import BaseArtifactService

from app.core.whiteboard.artifacts import load_whiteboard_snapshot
from app.models.simulation import SimulationSession, WhiteboardHistory
from app.schemas.simulation import ResearchExportResponse, ResearchExportTurnRecord

_CSV_COLUMNS = [
    "turn_index",
    "turn_id",
    "actor",
    "utterance_text",
    "focused_element_id",
    "board_diff_json",
    "board_version",
    "snapshot_file",
    "feedback_text",
    "fallback_triggered",
]


def _unpack_history_ops(
    raw_ops: Sequence[dict[str, Any]],
) -> tuple[list[dict[str, Any]], str | None, bool]:
    """Separate semantic ops from the optional ``_meta`` record stored on history rows."""
    ops: list[dict[str, Any]] = []
    focused_id: str | None = None
    fallback = False
    for entry in raw_ops:
        if "_meta" in entry and isinstance(entry["_meta"], dict):
            meta = entry["_meta"]
            focused_id = meta.get("focused_element_id")
            fallback = bool(meta.get("fallback_triggered", False))
        else:
            ops.append(dict(entry))
    return ops, focused_id, fallback


def _index_feedback(inline_feedback: Sequence[dict[str, Any]]) -> dict[str, str]:
    """Map ``turn_id`` to joined inline coaching feedback prose."""
    indexed: dict[str, str] = {}
    for entry in inline_feedback:
        turn_id = str(entry.get("turn_id", ""))
        items = [str(item) for item in (entry.get("items") or []) if str(item).strip()]
        if turn_id and items:
            indexed[turn_id] = "; ".join(items)
    return indexed


def _index_history(
    history: Sequence[WhiteboardHistory],
) -> dict[tuple[str, str], list[WhiteboardHistory]]:
    """Group ordered whiteboard history records per ``(turn_id, actor_kind)``."""
    indexed: dict[tuple[str, str], list[WhiteboardHistory]] = {}
    for row in history:
        actor_key = "teacher" if str(row.actor) == "teacher" else "student"
        indexed.setdefault((row.turn_id, actor_key), []).append(row)
    return indexed


@dataclass(frozen=True, slots=True)
class _TurnRecordInput:
    """Bundled inputs for building one paired ``ResearchExportTurnRecord``."""

    turn_index: int
    turn_id: str
    actor: str
    utterance_text: str
    feedback_text: str
    fallback_version: int


def _build_turn_record_from_history(
    item: _TurnRecordInput,
    history_row: WhiteboardHistory | None,
) -> tuple[ResearchExportTurnRecord, int]:
    """Create a ``ResearchExportTurnRecord`` paired with an optional history row."""
    if history_row is None:
        return (
            ResearchExportTurnRecord(
                turn_index=item.turn_index,
                turn_id=item.turn_id,
                actor=item.actor,
                utterance_text=item.utterance_text,
                board_version=item.fallback_version,
                feedback_text=item.feedback_text,
            ),
            item.fallback_version,
        )
    ops, focused_id, fallback = _unpack_history_ops(history_row.ops or [])
    return (
        ResearchExportTurnRecord(
            turn_index=item.turn_index,
            turn_id=item.turn_id,
            actor=item.actor,
            utterance_text=item.utterance_text,
            focused_element_id=focused_id,
            board_diff=ops,
            board_version=history_row.board_version,
            snapshot_file=history_row.artifact_key,
            feedback_text=item.feedback_text,
            fallback_triggered=fallback,
        ),
        history_row.board_version,
    )


def _pop_next_history(
    history_by_key: dict[tuple[str, str], list[WhiteboardHistory]],
    key: tuple[str, str],
) -> WhiteboardHistory | None:
    """Pop the earliest unused history record matching ``(turn_id, actor_kind)``."""
    rows = history_by_key.get(key)
    if not rows:
        return None
    return rows.pop(0)


def _collect_turn_records(
    *,
    messages: Sequence[dict[str, Any]],
    feedback_by_turn: dict[str, str],
    history_by_key: dict[tuple[str, str], list[WhiteboardHistory]],
) -> list[ResearchExportTurnRecord]:
    """Linearly pair ADK messages, whiteboard history, and inline feedback by ``turn_id``."""
    records: list[ResearchExportTurnRecord] = []
    latest_version = 0

    for msg in messages:
        author = str(msg.get("author", ""))
        metadata = msg.get("metadata") or {}
        turn_id = str(metadata.get("parent_turn_id") or f"msg_{len(records)}")
        actor_kind = "teacher" if author == "user" else "student"
        history_row = _pop_next_history(history_by_key, (turn_id, actor_kind))
        feedback = feedback_by_turn.get(turn_id, "") if actor_kind == "student" else ""
        rec, latest_version = _build_turn_record_from_history(
            _TurnRecordInput(
                turn_index=len(records),
                turn_id=turn_id,
                actor=author or actor_kind,
                utterance_text=str(msg.get("text", "")),
                feedback_text=feedback,
                fallback_version=latest_version,
            ),
            history_row,
        )
        records.append(rec)

    remaining = sorted(
        (row for rows in history_by_key.values() for row in rows),
        key=lambda r: (r.board_version, r.id or 0),
    )
    for row in remaining:
        actor_kind = "teacher" if str(row.actor) == "teacher" else "student"
        feedback = feedback_by_turn.get(row.turn_id, "") if actor_kind == "student" else ""
        rec, _ = _build_turn_record_from_history(
            _TurnRecordInput(
                turn_index=len(records),
                turn_id=row.turn_id,
                actor=str(row.actor),
                utterance_text="",
                feedback_text=feedback,
                fallback_version=row.board_version,
            ),
            row,
        )
        records.append(rec)
    return records


def build_research_export(
    run: SimulationSession,
    *,
    messages: Sequence[dict[str, Any]],
    inline_feedback: Sequence[dict[str, Any]],
    whiteboard_history: Sequence[WhiteboardHistory],
) -> ResearchExportResponse:
    """Assemble a pseudonymized ``ResearchExportResponse`` (no raw ``user_id`` or email)."""
    scenario_meta = (run.scenario_snapshot or {}).get("scenario") or {}
    turns = _collect_turn_records(
        messages=messages,
        feedback_by_turn=_index_feedback(inline_feedback),
        history_by_key=_index_history(whiteboard_history),
    )
    return ResearchExportResponse(
        run_id=run.id,
        research_subject_id=run.research_subject_id,
        mode=run.mode,
        app_version=run.app_version,
        prompt_template_version=run.prompt_template_version,
        whiteboard_enabled=bool(scenario_meta.get("whiteboard_enabled", False)),
        in_the_moment_feedback_enabled=bool(scenario_meta.get("in_the_moment_feedback_enabled", False)),
        scenario_snapshot=run.scenario_snapshot,
        resolved_llm_config=run.resolved_llm_config,
        created_at=run.created_at,
        turns=turns,
    )


def render_export_csv(export: ResearchExportResponse) -> str:
    """Serialize paired turn records as RFC 4180 CSV text."""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=_CSV_COLUMNS)
    writer.writeheader()
    for turn in export.turns:
        writer.writerow(
            {
                "turn_index": turn.turn_index,
                "turn_id": turn.turn_id,
                "actor": turn.actor,
                "utterance_text": turn.utterance_text,
                "focused_element_id": turn.focused_element_id or "",
                "board_diff_json": json.dumps(turn.board_diff),
                "board_version": turn.board_version,
                "snapshot_file": turn.snapshot_file or "",
                "feedback_text": turn.feedback_text,
                "fallback_triggered": str(turn.fallback_triggered).lower(),
            }
        )
    return buffer.getvalue()


async def build_export_zip(
    export: ResearchExportResponse,
    *,
    artifact_service: BaseArtifactService,
    user_id: int,
) -> bytes:
    """Build an offline-safe ZIP containing ``export.json``, ``turns.csv``, and snapshots."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("export.json", export.model_dump_json(indent=2))
        zf.writestr("turns.csv", render_export_csv(export))
        seen_files: set[str] = set()
        for turn in export.turns:
            filename = turn.snapshot_file
            if not filename or filename in seen_files:
                continue
            seen_files.add(filename)
            loaded = await load_whiteboard_snapshot(
                artifact_service,
                user_id=user_id,
                run_id=export.run_id,
                filename=filename,
            )
            if loaded is not None:
                zf.writestr(f"artifacts/{Path(filename).name}", loaded[0])
    return out.getvalue()
