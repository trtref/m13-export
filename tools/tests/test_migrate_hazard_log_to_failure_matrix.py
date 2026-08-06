from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "tools" / "migrate_hazard_log_to_failure_matrix.py"
SPEC = importlib.util.spec_from_file_location("hazard_recovery", TOOL)
assert SPEC is not None and SPEC.loader is not None
recovery = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = recovery
SPEC.loader.exec_module(recovery)


def test_live_recovery_preserves_exact_44_id_sequence():
    doc = recovery.build_recovered_matrix()
    assert [row["id"] for row in doc["entries"]] == [
        f"FM-{index:03d}" for index in range(1, 45)
    ]


def test_live_recovery_records_source_hash_and_no_verification_claim():
    doc = recovery.build_recovered_matrix()
    provenance = doc["provenance"]
    assert provenance["recovery_source"] == (
        "docs/system/standards/source_snapshots/"
        "milstd882e_hazard_log_2026-05-18.yaml"
    )
    assert provenance["recovery_source_sha256"] == recovery.RECOVERY_SNAPSHOT_SHA256
    assert provenance["verification_claims_revalidated"] is False


def test_duplicate_fm_id_fails_loud(tmp_path: Path):
    source = tmp_path / "hazards.yaml"
    source.write_text(
        yaml.safe_dump(
            {
                "hazard_records": [
                    {"fm_id": "FM-001"},
                    {"fm_id": "FM-001"},
                ]
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="duplicate fm_id"):
        recovery.build_recovered_matrix(source)


def test_incomplete_sequence_fails_loud(tmp_path: Path):
    source = tmp_path / "hazards.yaml"
    source.write_text(
        yaml.safe_dump({"hazard_records": [{"fm_id": "FM-001"}]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="exactly FM-001"):
        recovery.build_recovered_matrix(source)


def test_empty_catalog_fails_loud(tmp_path: Path):
    source = tmp_path / "hazards.yaml"
    source.write_text("hazard_records: []\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no recoverable"):
        recovery.build_recovered_matrix(source)
