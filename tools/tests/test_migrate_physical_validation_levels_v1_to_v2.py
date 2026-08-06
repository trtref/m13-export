"""Tests for the Rule #95 registry v1 to v2 migration."""
from __future__ import annotations

from pathlib import Path
import sys

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import migrate_physical_validation_levels_v1_to_v2 as migration  # noqa: E402


def _v1_document() -> dict:
    return {
        "schema_version": 1,
        "taxonomy": {
            "physical_validation_level": list(migration.pv.LEVELS),
            "kind": ["vehicle"],
            "dal": ["A", "B", "C", "D"],
        },
        "entries": [
            {
                "id": "rocket-a",
                "kind": "vehicle",
                "artifact_path": "rocket.yaml",
                "physical_validation_level": "catalog_only",
            }
        ],
    }


def test_positive_migration_adds_source_evidence_contract() -> None:
    migrated = migration.migrate_document(_v1_document())

    assert migrated["schema_version"] == 2
    assert migrated["taxonomy"]["source_evidence_basis"] == list(
        migration.pv.SOURCE_EVIDENCE_BASES
    )
    assert migrated["entries"][0]["source_evidence"] is None


def test_migration_preserves_v1_input_object() -> None:
    original = _v1_document()

    migration.migrate_document(original)

    assert original["schema_version"] == 1
    assert "source_evidence_basis" not in original["taxonomy"]
    assert "source_evidence" not in original["entries"][0]


def test_edge_v2_migration_is_idempotent() -> None:
    migrated = migration.migrate_document(_v1_document())

    assert migration.migrate_document(migrated) == migrated


def test_negative_unknown_schema_is_rejected() -> None:
    document = _v1_document()
    document["schema_version"] = 99

    with pytest.raises(migration.MigrationError, match="schema_version"):
        migration.migrate_document(document)


def test_cli_write_round_trip(tmp_path: Path) -> None:
    source = tmp_path / "registry-v1.yaml"
    output = tmp_path / "registry-v2.yaml"
    source.write_text(
        yaml.safe_dump(_v1_document(), sort_keys=False), encoding="utf-8"
    )

    assert migration.main(
        ["--registry", str(source), "--output", str(output), "--write"]
    ) == 0
    migrated = yaml.safe_load(output.read_text(encoding="utf-8"))
    assert migrated["schema_version"] == 2
    assert migrated["entries"][0]["source_evidence"] is None
