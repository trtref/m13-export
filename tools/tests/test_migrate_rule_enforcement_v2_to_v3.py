"""Fail-closed migration tests for enforcement-registry schema v3."""

from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import migrate_rule_enforcement_v2_to_v3 as migration  # noqa: E402


def _v2() -> dict:
    return {
        "schema_version": 2,
        "taxonomy": {
            "status": ["enforced", "gap", "guidance"],
            "guidance_reason": ["human_judgment", "retired"],
            "gap_priority": ["critical", "high", "medium"],
        },
        "definitions": {
            "enforced": "enforced",
            "gap": "legacy v2 gap definition",
            "guidance": "guidance",
        },
        "invariants": {"every_gap_has_hard_deadline": True},
        "gaps": {
            2: {
                "target_gate": "tools/check_two.py",
                "tracking": "J-RULES.ENFORCEMENT.GAP.002",
            },
            3: {
                "target_gate": "tools/check_three.py",
                "tracking": "J-RULES.ENFORCEMENT.GAP.003",
            },
        },
    }


def test_migration_bumps_schema_and_adds_closed_taxonomy(tmp_path: Path) -> None:
    migrated = migration.migrate(_v2(), repo_root=tmp_path)
    assert migrated["schema_version"] == 3
    assert migrated["taxonomy"]["gap_gate_status"] == [
        "planned",
        "partial",
        "exists",
    ]
    assert migrated["invariants"]["planned_gate_must_be_absent"] is True
    assert migrated["gap_gate_status_definitions"]["planned"].endswith("exist yet.")


def test_migration_marks_missing_target_as_planned(tmp_path: Path) -> None:
    migrated = migration.migrate(_v2(), repo_root=tmp_path)
    assert migrated["gaps"][2]["gate_status"] == "planned"


def test_migration_marks_existing_target_as_partial(tmp_path: Path) -> None:
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    (tools_dir / "check_two.py").write_text("raise SystemExit(0)\n")
    migrated = migration.migrate(_v2(), repo_root=tmp_path)
    assert migrated["gaps"][2]["gate_status"] == "partial"
    assert migrated["gaps"][3]["gate_status"] == "planned"


def test_migration_never_invents_exists_status(tmp_path: Path) -> None:
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    for name in ("check_two.py", "check_three.py"):
        (tools_dir / name).write_text("raise SystemExit(0)\n")
    migrated = migration.migrate(_v2(), repo_root=tmp_path)
    assert {entry["gate_status"] for entry in migrated["gaps"].values()} == {"partial"}


def test_migration_preserves_source_without_mutation(tmp_path: Path) -> None:
    source = _v2()
    before = copy.deepcopy(source)
    migrated = migration.migrate(source, repo_root=tmp_path)
    assert source == before
    assert migrated["gaps"][2]["target_gate"] == "tools/check_two.py"
    assert migrated["definitions"]["gap"] != source["definitions"]["gap"]


def test_migration_rejects_unsafe_target_path(tmp_path: Path) -> None:
    source = _v2()
    source["gaps"][2]["target_gate"] = "../check_two.py"
    with pytest.raises(ValueError, match="unsafe target_gate"):
        migration.migrate(source, repo_root=tmp_path)


def test_migration_rejects_wrong_version(tmp_path: Path) -> None:
    source = _v2()
    source["schema_version"] = 3
    with pytest.raises(ValueError, match="schema_version: 2"):
        migration.migrate(source, repo_root=tmp_path)


def test_cli_writes_reviewable_v3_registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    input_path = tmp_path / "v2.yaml"
    output_path = tmp_path / "v3.yaml"
    input_path.write_text(
        yaml.safe_dump(_v2(), allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "migrate_rule_enforcement_v2_to_v3.py",
            str(input_path),
            str(output_path),
            "--repo-root",
            str(tmp_path),
        ],
    )
    assert migration.main() == 0
    written = yaml.safe_load(output_path.read_text(encoding="utf-8"))
    assert written["schema_version"] == 3
    assert written["gaps"][2]["gate_status"] == "planned"
