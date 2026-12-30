"""Unit and static tests ensuring sensitive PII/token fields are not emitted in logs."""

import ast
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parents[3] / "app"
FORBIDDEN_LOG_KWARGS = frozenset({"email", "user_email", "token_part"})


def _find_sensitive_log_kwargs(source_dir: Path) -> list[str]:
    """Return 'path:line:kwarg' locations where logger.*(...) passes a forbidden kwarg."""
    violations: list[str] = []
    for py_file in sorted(source_dir.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if (
                isinstance(func, ast.Attribute)
                and isinstance(func.value, ast.Name)
                and func.value.id in {"logger", "_config_logger"}
            ):
                for kw in node.keywords:
                    if kw.arg in FORBIDDEN_LOG_KWARGS:
                        rel = py_file.relative_to(source_dir.parent)
                        violations.append(f"{rel}:{node.lineno}:{kw.arg}")
    return violations


@pytest.mark.unit
def test_no_sensitive_kwargs_in_logger_calls():
    """Verify no backend logger call passes raw email or token_part kwargs."""
    violations = _find_sensitive_log_kwargs(APP_DIR)
    assert violations == [], f"Found sensitive kwargs in logger calls: {violations}"


@pytest.mark.unit
def test_redact_sensitive_fields_processor():
    """Verify structlog redaction processor masks sensitive keys and preserves safe ones."""
    from app.core.logging import redact_sensitive_fields

    event = {
        "event": "auth_event",
        "email": "teacher@example.com",
        "User_Email": "other@example.com",
        "token_part": "eyJhbGciOi...",
        "password": "secret",
        "authorization": "Bearer abc",
        "user_id": 42,
        "session_id": "sess-1",
        "token_type": "session",
        "max_tokens": 2000,
    }
    redacted = redact_sensitive_fields(None, "info", event)

    assert redacted["email"] == "[REDACTED]"
    assert redacted["User_Email"] == "[REDACTED]"
    assert redacted["token_part"] == "[REDACTED]"
    assert redacted["password"] == "[REDACTED]"
    assert redacted["authorization"] == "[REDACTED]"
    assert redacted["user_id"] == 42
    assert redacted["session_id"] == "sess-1"
    assert redacted["token_type"] == "session"
    assert redacted["max_tokens"] == 2000
