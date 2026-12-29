"""Unit tests for offline FastAPI OpenAPI schema generation and strict enum DTO exports."""

import pytest

from app.main import app
from scripts.export_openapi import _find_duplicate_operation_ids


@pytest.mark.unit
def test_openapi_schema_has_no_duplicate_operation_ids():
    """Every route/method in FastAPI's OpenAPI schema must carry a unique operationId."""
    schema = app.openapi()
    assert _find_duplicate_operation_ids(schema) == []


@pytest.mark.unit
def test_openapi_exports_core_paths_and_strict_enums():
    """Key REST paths and StrEnum schemas must exist for Hey API codegen."""
    schema = app.openapi()
    paths = schema["paths"]
    schemas = schema["components"]["schemas"]

    assert "/api/v1/sessions" in paths
    assert "/api/v1/llm-config" in paths
    assert "/api/v1/llm-models" in paths
    assert "/api/v1/health" in paths
    assert "/health" in paths

    for retired in ("/api/v1/chatbot/chat", "/api/v1/tts/{audio_id}", "/api/v1/scenario/set-current-by-id"):
        assert retired not in paths, f"Retired route still exported: {retired}"

    for enum_name in ("ThinkingLevel", "AgentType", "SimulationMode", "OrchestratorBackend"):
        assert enum_name in schemas, f"Missing OpenAPI enum schema: {enum_name}"
        assert "enum" in schemas[enum_name]


@pytest.mark.unit
def test_find_duplicate_operation_ids_detects_collisions():
    """Duplicate operationIds across paths/methods are reported in sorted order."""
    schema: dict[str, object] = {
        "paths": {
            "/a": {
                "get": {"operationId": "dup_z"},
                "post": {"operationId": "unique_op"},
                "parameters": [{"name": "ignored"}],
            },
            "/b": {
                "get": {"operationId": "dup_a"},
                "delete": {"operationId": "dup_z"},
            },
            "/c": {
                "put": {"operationId": "dup_a"},
            },
        }
    }
    assert _find_duplicate_operation_ids(schema) == ["dup_a", "dup_z"]
