"""Static test ensuring structured logger calls do not emit raw email PII."""

import ast
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parents[3] / "app"


def _find_email_log_kwargs(source_dir: Path) -> list[str]:
    """Return 'path:line' locations where logger.*(...) passes an email= kwarg."""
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
                if any(kw.arg == "email" for kw in node.keywords):
                    rel = py_file.relative_to(source_dir.parent)
                    violations.append(f"{rel}:{node.lineno}")
    return violations


@pytest.mark.unit
def test_no_raw_email_kwargs_in_logger_calls():
    """Verify no backend logger call passes raw email= PII as a structured field."""
    violations = _find_email_log_kwargs(APP_DIR)
    assert violations == [], f"Found raw email= kwargs in logger calls: {violations}"
