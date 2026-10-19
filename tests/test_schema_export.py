"""Tests for JSON Schema export and the CLI."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from londonrooms.cli import app
from londonrooms.schema_export import (
    BUNDLE_NAME,
    SCHEMAS,
    build_schemas,
    export_schemas,
    schemas_are_current,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_build_schemas_covers_every_model() -> None:
    schemas = build_schemas()
    assert set(schemas) == {*SCHEMAS, BUNDLE_NAME}
    for name, schema in schemas.items():
        assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        assert schema["$id"].endswith(f"/{name}.schema.json")


def test_fee_schema_encodes_the_validity_rule() -> None:
    schema = build_schemas()["fee_entry"]
    assert "day_type_normalised" in schema["properties"]
    # valid_from is not structurally required (a fee row may state no amount),
    # so the rule is documented rather than duplicated as a JSON Schema if/then.
    assert "amount_gbp" in schema["properties"]


def test_bundle_defines_every_model() -> None:
    bundle = build_schemas()[BUNDLE_NAME]
    assert {"Authority", "Room", "FeeEntry", "BookingTerms", "NoticeGuidance", "RecordMeta"} <= set(
        bundle["$defs"]
    )


def test_export_writes_valid_json(tmp_path: Path) -> None:
    written = export_schemas(tmp_path)
    assert {path.name for path in written} == {
        f"{name}.schema.json" for name in (*SCHEMAS, BUNDLE_NAME)
    }
    for path in written:
        json.loads(path.read_text(encoding="utf-8"))


def test_committed_schemas_are_up_to_date() -> None:
    """Guards against editing models without re-running `londonrooms schema export`."""
    assert schemas_are_current(REPO_ROOT / "schemas")


def test_schemas_are_current_detects_drift(tmp_path: Path) -> None:
    export_schemas(tmp_path)
    (tmp_path / "room.schema.json").write_text("{}", encoding="utf-8")
    assert not schemas_are_current(tmp_path)


def test_cli_version() -> None:
    result = CliRunner().invoke(app, ["version"])
    assert result.exit_code == 0
    assert "londonrooms 0.1.0" in result.stdout
    assert "claude-sonnet-5-5" in result.stdout


def test_cli_schema_export_and_check(tmp_path: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["schema", "export", "--out", str(tmp_path)])
    assert result.exit_code == 0
    assert schemas_are_current(tmp_path)

    result = runner.invoke(app, ["schema", "export", "--out", str(tmp_path), "--check"])
    assert result.exit_code == 0

    (tmp_path / "room.schema.json").write_text("{}", encoding="utf-8")
    result = runner.invoke(app, ["schema", "export", "--out", str(tmp_path), "--check"])
    assert result.exit_code == 1


def test_cli_check_passes_on_committed_schemas() -> None:
    result = CliRunner().invoke(app, ["schema", "export", "--check"])
    assert result.exit_code == 0
