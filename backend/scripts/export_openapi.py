"""Offline OpenAPI schema exporter with duplicate operationId verification."""

import argparse
import json
import os
import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = BACKEND_DIR.parent / "frontend" / "openapi.json"
HTTP_METHODS = frozenset({"get", "post", "put", "patch", "delete", "options", "head", "trace"})


def _bootstrap_backend_env() -> None:
    """Ensure test env and backend import path are set before importing FastAPI app."""
    os.environ.setdefault("APP_ENV", "test")
    backend_str = str(BACKEND_DIR)
    if backend_str not in sys.path:
        sys.path.insert(0, backend_str)


def _iter_path_operation_ids(path_item: object) -> Iterator[str]:
    """Yield operationId strings declared on HTTP method entries of a path item."""
    if not isinstance(path_item, dict):
        return
    for method, operation in path_item.items():
        if method.lower() not in HTTP_METHODS or not isinstance(operation, dict):
            continue
        op_id = operation.get("operationId")
        if isinstance(op_id, str):
            yield op_id


def _find_duplicate_operation_ids(schema: dict[str, object]) -> list[str]:
    """Return sorted duplicate operationId values across all paths and methods."""
    paths = schema.get("paths")
    if not isinstance(paths, dict):
        return []
    counts = Counter(op_id for path_item in paths.values() for op_id in _iter_path_operation_ids(path_item))
    return sorted(op_id for op_id, count in counts.items() if count > 1)


def export_openapi(output_path: Path) -> None:
    """Export FastAPI's OpenAPI schema deterministically to ``output_path``."""
    _bootstrap_backend_env()
    from app.main import app

    schema = app.openapi()
    duplicates = _find_duplicate_operation_ids(schema)
    if duplicates:
        raise SystemExit(f"Duplicate OpenAPI operationIds detected: {duplicates}")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main() -> None:
    """CLI entrypoint for offline OpenAPI export."""
    _bootstrap_backend_env()
    parser = argparse.ArgumentParser(description="Export Rehearsed OpenAPI schema offline.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Target JSON path")
    args = parser.parse_args()
    export_openapi(args.output.resolve())


if __name__ == "__main__":
    main()
