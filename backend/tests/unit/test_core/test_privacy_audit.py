"""Static IRB/FERPA privacy audit and ``adk_trace_context`` guardrail tests."""

import ast
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.core.adk.telemetry import adk_trace_context

_APP_DIR = Path(__file__).resolve().parents[3] / "app"
_LOGGER_METHODS = frozenset({"debug", "info", "warning", "error", "exception", "critical"})
_FORBIDDEN_LOG_KWARGS = frozenset({"email", "user_email"})


def _iter_app_py_files() -> list[Path]:
    """Return all Python source files under ``backend/app/`` sorted for determinism."""
    return sorted(_APP_DIR.rglob("*.py"))


def _is_observe_decorator(node: ast.expr) -> bool:
    """Return True when a decorator node references ``observe``."""
    if isinstance(node, ast.Name):
        return node.id == "observe"
    if isinstance(node, ast.Attribute):
        return node.attr == "observe"
    if isinstance(node, ast.Call):
        return _is_observe_decorator(node.func)
    return False


def _has_capture_input_false(node: ast.expr) -> bool:
    """Return True when an ``@observe(...)`` call explicitly disables input capture."""
    if not isinstance(node, ast.Call):
        return False
    return any(
        kw.arg == "capture_input" and isinstance(kw.value, ast.Constant) and kw.value.value is False
        for kw in node.keywords
    )


def _has_forbidden_logger_kwarg(call: ast.Call) -> str | None:
    """Return the forbidden keyword name if ``call`` is a ``logger.<level>(...)`` call."""
    func = call.func
    if not isinstance(func, ast.Attribute) or func.attr not in _LOGGER_METHODS:
        return None
    if not isinstance(func.value, ast.Name) or func.value.id != "logger":
        return None
    for kw in call.keywords:
        if kw.arg in _FORBIDDEN_LOG_KWARGS:
            return kw.arg
    return None


@pytest.mark.unit
class TestPrivacyAudit:
    """Verify PII never leaks into Langfuse traces or structured backend logs."""

    def test_no_legacy_observe_decorators_in_app(self) -> None:
        violations: list[str] = []
        for path in _iter_app_py_files():
            rel = path.relative_to(_APP_DIR)
            is_adk_module = rel.parts[:2] == ("core", "adk")
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    for dec in node.decorator_list:
                        if not _is_observe_decorator(dec):
                            continue
                        if not (is_adk_module and _has_capture_input_false(dec)):
                            violations.append(f"{rel}:{node.lineno}:{node.name}")
        assert violations == [], f"Found unsafe or legacy @observe decorators: {violations}"

    def test_propagate_attributes_only_in_adk_telemetry(self) -> None:
        allowed = Path("core/adk/telemetry.py")
        offenders: list[str] = []
        for path in _iter_app_py_files():
            rel = path.relative_to(_APP_DIR)
            if rel == allowed:
                continue
            source = path.read_text(encoding="utf-8")
            if "propagate_attributes" in source:
                offenders.append(str(rel))
        assert offenders == [], f"propagate_attributes must only live in {allowed}: {offenders}"

    def test_no_raw_email_logged_in_app(self) -> None:
        violations: list[str] = []
        for path in _iter_app_py_files():
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    bad_kw = _has_forbidden_logger_kwarg(node)
                    if bad_kw is not None:
                        violations.append(f"{path.relative_to(_APP_DIR)}:{node.lineno}:{bad_kw}")
        assert violations == [], f"Found raw email fields in logger calls: {violations}"

    def test_adk_trace_context_strips_pii_metadata_and_rejects_email_subject(self) -> None:
        with pytest.raises(ValueError, match="opaque pseudonym"):
            with adk_trace_context(
                run_id="run-1",
                research_subject_id="teacher@example.edu",
            ):
                pass

        with pytest.raises(ValueError, match="opaque pseudonym"):
            with adk_trace_context(
                run_id="run-1",
                research_subject_id="   ",
            ):
                pass

        mock_propagate = MagicMock()
        mock_propagate.return_value.__enter__ = MagicMock(return_value=None)
        mock_propagate.return_value.__exit__ = MagicMock(return_value=False)

        with patch("app.core.adk.telemetry.propagate_attributes", mock_propagate):
            with adk_trace_context(
                run_id="run-42",
                research_subject_id="subj_abcdef0123456789",
                metadata={
                    "scenario_name": "Linear Systems",
                    "turn_id": "t-1",
                    "email": "teacher@example.edu",
                    "user_email": "teacher@example.edu",
                    "password": "secret",
                    "token": "jwt-token",
                    "raw_user_id": 99,
                    "api_secret": "shh",
                    "authorization": "Bearer xyz",
                    "ssn": "000-00-0000",
                },
            ):
                pass

        mock_propagate.assert_called_once()
        kwargs = mock_propagate.call_args.kwargs
        assert kwargs["session_id"] == "run-42"
        assert kwargs["user_id"] == "subj_abcdef0123456789"
        assert kwargs["metadata"] == {
            "scenario_name": "Linear Systems",
            "turn_id": "t-1",
        }
