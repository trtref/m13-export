#!/usr/bin/env python3
"""Acceptance tests for the one-time Stage 6 hardware ID migration archive."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
TOOL_PATH = ROOT / "tools/hardware_stage6_legacy_migration.py"
FIXTURE_PATH = ROOT / "docs/audits/2026-07-21-hardware-stage6-legacy-id-migration-fixture.json"

spec = importlib.util.spec_from_file_location("hardware_stage6_legacy_migration", TOOL_PATH)
assert spec is not None and spec.loader is not None
migration = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = migration
spec.loader.exec_module(migration)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _copy_migration_sources(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    shutil.copytree(ROOT / "data/hw_catalog", repo / "data/hw_catalog")
    shutil.copytree(ROOT / "data/components", repo / "data/components")
    return repo


def _tree_hashes(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): _sha256(path)
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_archival_fixture_covers_every_pre_cutover_id_and_target() -> None:
    committed = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    live = migration.build_report(ROOT)

    assert committed == live
    assert committed["summary"] == {
        "mapped": 43,
        "retired": 4,
        "total": 49,
        "unmappable": 2,
    }
    identities = [(row["source"], row["legacy_id"]) for row in committed["decisions"]]
    assert len(identities) == len(set(identities)) == 49

    canonical_targets = migration.canonical_target_ids(ROOT)
    for row in committed["decisions"]:
        if row["disposition"] == "mapped":
            assert row["canonical_id"] in canonical_targets
        else:
            assert row["canonical_id"] is None
            assert row["reason"]


def test_report_is_byte_deterministic_and_contains_no_runtime_alias_contract() -> None:
    first = migration.report_bytes(ROOT)
    second = migration.report_bytes(ROOT)
    assert first == second
    assert hashlib.sha256(first).hexdigest() == hashlib.sha256(second).hexdigest()

    source = TOOL_PATH.read_text(encoding="utf-8")
    assert "m13_py.server" not in source
    assert "/api/" not in source
    assert "HardwareCatalogV2" in source  # documentation only, never imported


def test_unknown_l2_identity_fails_loudly_instead_of_guessing(tmp_path: Path) -> None:
    repo = _copy_migration_sources(tmp_path)
    sensors_path = repo / "data/hw_catalog/sensors.yaml"
    sensors = yaml.safe_load(sensors_path.read_text(encoding="utf-8"))
    sensors.append(
        {
            "schema_version": "1.0.0",
            "catalog_id": "vendor/unknown-sensor",
            "kind": "imu",
        }
    )
    sensors_path.write_text(yaml.safe_dump(sensors, sort_keys=False), encoding="utf-8")

    with pytest.raises(migration.MigrationError, match="no reviewed migration decision"):
        migration.build_report(repo)


def test_archive_is_byte_exact_and_does_not_mutate_runtime_or_signed_artifacts(
    tmp_path: Path,
) -> None:
    repo = _copy_migration_sources(tmp_path)
    signed_dir = repo / "signed-artifacts"
    signed_dir.mkdir()
    signed_artifact = signed_dir / "hardware.json"
    signed_artifact.write_text(
        json.dumps({"signed_hash": "a" * 64, "payload": {"board": "px4/fmu-v6x"}}),
        encoding="utf-8",
    )

    before_catalogs = _tree_hashes(repo / "data")
    before_signed = signed_artifact.read_bytes()
    archive = tmp_path / "cutover-archive"
    result = migration.create_archive(repo, archive)

    assert result["backed_up_files"] == len(before_catalogs)
    assert _tree_hashes(repo / "data") == before_catalogs
    assert signed_artifact.read_bytes() == before_signed

    manifest = json.loads((archive / "backup-manifest.json").read_text(encoding="utf-8"))
    for row in manifest["files"]:
        if not row["source"].startswith("data/"):
            continue
        original = repo / row["source"]
        backup = archive / row["archive_path"]
        assert backup.read_bytes() == original.read_bytes()
        assert row["sha256"] == _sha256(original)
        assert row["size_bytes"] == original.stat().st_size


def test_archive_refuses_runtime_catalog_overlap_and_existing_target(
    tmp_path: Path,
) -> None:
    repo = _copy_migration_sources(tmp_path)
    with pytest.raises(migration.MigrationError, match="overlaps protected"):
        migration.create_archive(repo, repo / "data/components/cutover-backup")

    existing = tmp_path / "already-exists"
    existing.mkdir()
    with pytest.raises(migration.MigrationError, match="refusing overwrite"):
        migration.create_archive(repo, existing)


def test_signed_legacy_draft_is_refused_before_any_archive_is_created(
    tmp_path: Path,
) -> None:
    repo = _copy_migration_sources(tmp_path)
    signed_draft = tmp_path / "signed-draft.json"
    signed_draft.write_text(
        json.dumps(
            {
                "selectedBoardId": "px4/fmu-v6x",
                "sensorAssignments": [],
                "selectedProtocolIds": [],
                "signedHash": "b" * 64,
            }
        ),
        encoding="utf-8",
    )
    archive = tmp_path / "must-not-exist"

    with pytest.raises(migration.MigrationError, match="signed legacy draft refused"):
        migration.create_archive(repo, archive, [signed_draft])
    assert not archive.exists()


def test_unsigned_draft_is_backed_up_and_never_promoted_to_authority(
    tmp_path: Path,
) -> None:
    repo = _copy_migration_sources(tmp_path)
    draft = tmp_path / "legacy-draft.json"
    original = json.dumps(
        {
            "selectedBoardId": "px4/fmu-v6x",
            "sensorAssignments": [
                {
                    "sensor_id": "bosch/bmi088",
                    "bus_kind": "spi",
                    "bus_instance": "SPI3",
                },
                {"sensor_id": "ublox/zed-f9p", "bus_kind": "uart"},
            ],
            "selectedProtocolIds": ["mavlink-v2", "ubx"],
            "missionClass": "tactical",
            "targetDal": "B",
            "notes": "preserve exactly",
        },
        sort_keys=True,
    ).encode("utf-8")
    draft.write_bytes(original)
    archive = tmp_path / "draft-archive"

    migration.create_archive(repo, archive, [draft])
    manifest = json.loads((archive / "backup-manifest.json").read_text(encoding="utf-8"))
    draft_row = next(row for row in manifest["files"] if row["source"].startswith("legacy-draft:"))
    assert (archive / draft_row["archive_path"]).read_bytes() == original
    assert draft.read_bytes() == original

    report = json.loads((archive / "migration-report.json").read_text(encoding="utf-8"))
    envelope_path = archive / report["legacy_drafts"][0]["migration_path"]
    envelope = json.loads(envelope_path.read_text(encoding="utf-8"))
    assert envelope["authority"] == "none"
    assert envelope["status"] == "blocked"
    assert envelope["canonical_projection"]["board_component_id"] == "board/pixhawk-6x"
    assert (
        envelope["canonical_projection"]["sensor_assignments"][0]["canonical_component_id"]
        == "component/imu-bmi088"
    )
    assert (
        envelope["canonical_projection"]["sensor_assignments"][1]["canonical_component_id"] is None
    )
    assert envelope["blocked_identities"][0]["legacy_id"] == "ublox/zed-f9p"
    assert envelope["required_manual_fields"]
    assert "configuration_id" not in envelope


def test_conflicting_legacy_board_aliases_fail_loudly(tmp_path: Path) -> None:
    draft = tmp_path / "conflicting-draft.json"
    draft.write_text(
        json.dumps(
            {
                "selectedBoardId": "px4/fmu-v6x",
                "board_id": "micoair/h743",
                "sensorAssignments": [],
                "selectedProtocolIds": [],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(migration.MigrationError, match="conflicting legacy draft aliases"):
        migration.project_legacy_draft(draft, migration.inventory_decisions(ROOT))


def test_dry_run_main_has_no_filesystem_side_effect(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _copy_migration_sources(tmp_path)
    before = _tree_hashes(repo)
    assert migration.main(["--repo-root", str(repo)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["summary"]["total"] == 49
    assert _tree_hashes(repo) == before
