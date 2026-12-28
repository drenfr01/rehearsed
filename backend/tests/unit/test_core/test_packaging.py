"""Unit tests verifying container hardening and lean backend packaging."""

import tomllib
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[3]


@pytest.mark.unit
def test_dockerfile_uses_non_root_uv_and_proxy_flags():
    """Dockerfile must use frozen prod uv sync, non-root USER, and Cloud Run uvicorn flags."""
    content = (BACKEND_DIR / "Dockerfile").read_text()

    assert "uv sync --frozen --no-dev" in content
    assert "USER app" in content
    assert "--proxy-headers" in content
    assert "--forwarded-allow-ips" in content
    assert "--timeout-graceful-shutdown" in content
    assert "requirements.txt" not in content


@pytest.mark.unit
def test_requirements_txt_removed():
    """Obsolete requirements.txt must stay deleted so uv.lock is the single source of truth."""
    assert not (BACKEND_DIR / "requirements.txt").exists()


@pytest.mark.unit
def test_pyproject_excludes_dev_and_retired_packages_from_prod_deps():
    """Dev tools and unused/unmaintained libraries must not appear in [project].dependencies."""
    data = tomllib.loads((BACKEND_DIR / "pyproject.toml").read_text())
    deps = {
        dep.split(">")[0].split("<")[0].split("=")[0].split("[")[0].strip().lower()
        for dep in data["project"]["dependencies"]
    }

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
