"""Dump the OpenAPI contract to ``backend/openapi.json`` without running a server.

Phase 2's ``gen_sdk.sh`` consumes this file via openapi-generator.

Usage: ``uv run python scripts/export_openapi.py`` (run from ``backend/``).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_PATH = PROJECT_ROOT / "openapi.json"


def main() -> None:
    # Executing a file puts ``scripts/`` on sys.path; make ``app`` importable.
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))

    from app.main import create_app

    schema = create_app().openapi()
    OUTPUT_PATH.write_text(json.dumps(schema, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
