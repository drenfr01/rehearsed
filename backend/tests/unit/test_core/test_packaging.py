"""Unit tests verifying container hardening and lean backend packaging."""

import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.version import Version

BACKEND_DIR = Path(__file__).resolve().parents[3]


def _active_dockerfile_lines(content: str) -> list[str]:
    """Return non-empty, non-comment lines from a Dockerfile."""
    return [line.strip() for line in content.splitlines() if line.strip() and not line.strip().startswith("#")]


@pytest.mark.unit
def test_dockerfile_uses_non_root_uv_and_proxy_flags():
    """Dockerfile must use frozen prod uv sync, non-root USER, writable LOG_DIR, and Cloud Run uvicorn flags."""
    active = "\n".join(_active_dockerfile_lines((BACKEND_DIR / "Dockerfile").read_text()))

    assert "uv sync --frozen --no-dev" in active
    assert "USER app" in active
    assert "LOG_DIR=/tmp/logs" in active
    assert "--proxy-headers" in active
    assert "--forwarded-allow-ips" in active
    assert "--timeout-graceful-shutdown" in active
    assert "chown -R app:app /app" not in active
    assert "requirements.txt" not in active


@pytest.mark.unit
def test_requirements_txt_removed():
    """Obsolete requirements.txt must stay deleted so uv.lock is the single source of truth."""
    assert not (BACKEND_DIR / "requirements.txt").exists()


@pytest.mark.unit
def test_legacy_evals_and_eval_group_removed():
    """Legacy template evaluator files and eval dependency group must stay deleted."""
    legacy_paths = (
        BACKEND_DIR / "evals" / "main.py",
        BACKEND_DIR / "evals" / "evaluator.py",
        BACKEND_DIR / "evals" / "helpers.py",
        BACKEND_DIR / "evals" / "schemas.py",
        BACKEND_DIR / "evals" / "metrics",
    )
    for path in legacy_paths:
        assert not path.exists(), f"Legacy eval artifact should stay deleted: {path}"
    data = tomllib.loads((BACKEND_DIR / "pyproject.toml").read_text())
    assert "eval" not in data.get("dependency-groups", {})


@pytest.mark.unit
def test_pyproject_excludes_dev_and_retired_packages_from_prod_deps():
    """Dev tools and unused/unmaintained libraries must not appear in [project].dependencies."""
    data = tomllib.loads((BACKEND_DIR / "pyproject.toml").read_text())
    requirements = [Requirement(dep) for dep in data["project"]["dependencies"]]
    deps = {req.name.lower() for req in requirements}

    forbidden = {
        "black",
        "pylint",
        "mypy",
        "isort",
        "pytest-cov",
        "pytest-asyncio",
        "passlib",
        "python-jose",
        "supabase",
        "langchain-openai",
        "langchain-community",
        "langchain",
        "langchain-core",
        "langchain-google-genai",
        "langgraph",
        "langgraph-checkpoint-postgres",
        "google-cloud-speech",
        "duckduckgo-search",
        "ddgs",
        "starlette-prometheus",
    }
    assert deps.isdisjoint(forbidden), f"Unexpected packages in prod deps: {deps & forbidden}"

    sqlmodel_req = next(req for req in requirements if req.name.lower() == "sqlmodel")
    assert Version("0.0.24") not in sqlmodel_req.specifier
    assert Version("0.0.53") in sqlmodel_req.specifier
