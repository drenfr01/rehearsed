"""Offline OpenAPI schema exporter with duplicate operationId verification."""

import argparse
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("APP_ENV", "test")

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

DEFAULT_OUTPUT = BACKEND_DIR.parent / "frontend" / "openapi.json"
HTTP_METHODS = frozenset({"get", "post", "put", "patch", "delete", "options", "head", "trace"})


def _find_duplicate_operation_ids(schema: dict[str, object]) -> list[str]:
    """Return sorted duplicate operationId values across all paths and methods."""
    seen: set[str] = set()
    duplicates: set[str] = set()
    paths = schema.get("paths", {})
    if not isinstance(paths, dict):
        return []
    for path_item in paths.values():
        if not isinstance(path_item, dict):
            continue
        for method, operation in path_item.items():
            if method.lower() not in HTTP_METHODS or not isinstance(operation, dict):
                continue
            op_id = operation.get("operationId")
            if not isinstance(op_id, str):
                continue
            if op_id in seen:
                duplicates.add(op_id)
            seen.add(op_id)
    return sorted(duplicates)


def export_openapi(output_path: Path) -> None:
    """Export FastAPI's OpenAPI schema deterministically to ``output_path``."""
    from app.main import app

    schema = app.openapi()
    duplicates = _find_duplicate_operation_ids(schema)
    if duplicates:
        raise SystemExit(f"Duplicate OpenAPI operationIds detected: {duplicates}")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main() -> None:
    """CLI entrypoint for offline OpenAPI export."""
    parser = argparse.ArgumentParser(description="Export Rehearsed OpenAPI schema offline.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Target JSON path")
    args = parser.parse_args()
    export_openapi(args.output.resolve())


if __name__ == "__main__":
    main()
