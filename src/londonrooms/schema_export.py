"""Export JSON Schema documents for the dataset models.

The exported schemas are committed to ``schemas/`` so that any consumer (and the
review step) can validate data files without importing this package.

Schemas are generated in **validation** mode: they describe what is accepted.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from pydantic.json_schema import models_json_schema

from londonrooms import models

JSON_SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"
SCHEMA_BASE_URI = "https://londonrooms.local/schemas"

#: Ordered mapping of output file stem -> model.
SCHEMAS: dict[str, type[BaseModel]] = {
    "record_meta": models.RecordMeta,
    "authority": models.Authority,
    "room": models.Room,
    "fee_entry": models.FeeEntry,
    "booking_terms": models.BookingTerms,
    "notice_guidance": models.NoticeGuidance,
    "approved_venue_fee": models.ApprovedVenueFee,
    "council_fact": models.CouncilFact,
    "room_fact": models.RoomFact,
}

BUNDLE_NAME = "bundle"


def _dumps(payload: Any) -> str:
    return json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def build_schemas() -> dict[str, dict[str, Any]]:
    """Return ``{file_stem: json_schema}`` for every dataset model, plus the bundle."""
    schemas: dict[str, dict[str, Any]] = {}

    for name, model in SCHEMAS.items():
        schema = model.model_json_schema(mode="validation")
        schema["$schema"] = JSON_SCHEMA_DIALECT
        schema["$id"] = f"{SCHEMA_BASE_URI}/{name}.schema.json"
        schemas[name] = schema

    # ``models_json_schema`` returns ``(definitions, json_schema)`` where the
    # json_schema already exposes every model under ``$defs``.
    _definitions, bundle = models_json_schema(
        [(model, "validation") for model in SCHEMAS.values()],
        title="London register office ceremony data",
    )
    bundle["$schema"] = JSON_SCHEMA_DIALECT
    bundle["$id"] = f"{SCHEMA_BASE_URI}/{BUNDLE_NAME}.schema.json"
    schemas[BUNDLE_NAME] = bundle

    return schemas


def export_schemas(out_dir: Path) -> list[Path]:
    """Write every schema to ``out_dir`` and return the written paths."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name, schema in build_schemas().items():
        path = out_dir / f"{name}.schema.json"
        path.write_text(_dumps(schema), encoding="utf-8")
        written.append(path)
    return written


def schemas_are_current(out_dir: Path) -> bool:
    """True when the files in ``out_dir`` already match the generated schemas."""
    for name, schema in build_schemas().items():
        path = out_dir / f"{name}.schema.json"
        if not path.exists() or path.read_text(encoding="utf-8") != _dumps(schema):
            return False
    return True


def main() -> int:
    """Entry point for ``python -m londonrooms.schema_export``."""
    import argparse

    parser = argparse.ArgumentParser(description="Export JSON Schemas for the dataset models.")
    parser.add_argument("--out", type=Path, default=Path("schemas"), help="output directory")
    parser.add_argument(
        "--check",
        action="store_true",
        help="do not write; exit non-zero if the committed schemas are out of date",
    )
    args = parser.parse_args()

    if args.check:
        if schemas_are_current(args.out):
            print(f"schemas in {args.out} are up to date")
            return 0
        print(f"schemas in {args.out} are out of date; run: londonrooms schema export")
        return 1

    for path in export_schemas(args.out):
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
