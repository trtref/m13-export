"""Tests for evidence-bound Rule #95 level promotion."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import promote_validation_level as tool  # noqa: E402


def _write_registry(tmp_path: Path, *, synthetic: bool = False) -> Path:
    registry = {
        "schema_version": 2,
        "taxonomy": {
            "physical_validation_level": list(tool.pv.LEVELS),
            "source_evidence_basis": list(tool.pv.SOURCE_EVIDENCE_BASES),
            "kind": [
                "vehicle",
                "board",
                "aero_csv",
                "sensor_model",
                "actuator_model",
                "driver",
                "atmosphere_profile",
            ],
            "dal": ["A", "B", "C", "D"],
        },
        "dal_minimum_levels": {
            "dal_d_sign": "catalog_only",
            "dal_c_sign": "cfd_validated",
            "dal_b_sign": "wind_tunnel_validated",
            "dal_a_sign": "pcb_fabricated",
            "dal_a_release": "hil_bench_tested",
            "field_deployment": "full_scale_flown",
        },
        "release_gate": {
            "max_catalog_only_pct": 50,
            "required_for_release_tag": "cfd_validated",
        },
        "enforcement": {"blocking_from": "2026-08-30"},
        "entries": [
            {
                "id": "artifact-a",
                "kind": "aero_csv" if synthetic else "vehicle",
                "artifact_path": "artifact.yaml",
                "physical_validation_level": "catalog_only",
                "validation_evidence": None,
                "validation_history": [],
                "dal": "B",
                **({"aero_source": "synthetic"} if synthetic else {}),
            }
        ],
    }
    path = tmp_path / "registry.yaml"
    path.write_text(yaml.safe_dump(registry, sort_keys=False), encoding="utf-8")
    (tmp_path / "artifact.yaml").write_text("id: fixture\n", encoding="utf-8")
    report = tmp_path / "docs/validation/report.md"
    report.parent.mkdir(parents=True)
    report.write_text("bench evidence\n", encoding="utf-8")
    return path


def _promote(tmp_path: Path, registry_path: Path, **changes: object) -> dict:
    arguments = {
        "registry_path": registry_path,
        "repo_root": tmp_path,
        "artifact_id": "artifact-a",
        "new_level": "cfd_validated",
        "report_path": "docs/validation/report.md",
        "performed_at": "2026-07-31",
        "performed_by": "test-lab",
        "environment": {"rig": "fixture"},
        "reason": "first physical correlation",
        "dry_run": False,
    }
    arguments.update(changes)
    return tool.promote(**arguments)


def test_promotion_writes_evidence_and_append_only_history(tmp_path: Path) -> None:
    registry_path = _write_registry(tmp_path)
    result = _promote(tmp_path, registry_path)
    updated = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    entry = updated["entries"][0]
    assert result["from"] == "catalog_only"
    assert result["to"] == "cfd_validated"
    assert entry["physical_validation_level"] == "cfd_validated"
    assert entry["validation_evidence"]["report_path"] == (
        "docs/validation/report.md"
    )
    assert entry["validation_history"][0]["from"] == "catalog_only"
    assert entry["validation_history"][0]["to"] == "cfd_validated"


def test_dry_run_does_not_mutate_registry(tmp_path: Path) -> None:
    registry_path = _write_registry(tmp_path)
    before = registry_path.read_bytes()
    result = _promote(tmp_path, registry_path, dry_run=True)
    assert result["dry_run"] is True
    assert registry_path.read_bytes() == before


def test_missing_evidence_report_is_refused(tmp_path: Path) -> None:
    registry_path = _write_registry(tmp_path)
    with pytest.raises(tool.PromotionError, match="does not exist"):
        _promote(
            tmp_path,
            registry_path,
            report_path="docs/validation/missing.md",
        )


def test_non_increasing_level_is_refused(tmp_path: Path) -> None:
    registry_path = _write_registry(tmp_path)
    with pytest.raises(tool.PromotionError, match="must increase level"):
        _promote(tmp_path, registry_path, new_level="catalog_only")


def test_report_path_cannot_escape_repository(tmp_path: Path) -> None:
    registry_path = _write_registry(tmp_path)
    outside = tmp_path.parent / "outside-rule95-evidence.md"
    outside.write_text("not repository evidence\n", encoding="utf-8")
    try:
        with pytest.raises(tool.PromotionError, match="inside the repository"):
            _promote(tmp_path, registry_path, report_path=str(outside))
    finally:
        outside.unlink()


def test_synthetic_aero_promotion_is_refused(tmp_path: Path) -> None:
    registry_path = _write_registry(tmp_path, synthetic=True)
    with pytest.raises(tool.PromotionError, match="synthetic aero"):
        _promote(tmp_path, registry_path)


@pytest.mark.parametrize("field", ["performed_by", "reason"])
def test_empty_audit_identity_is_refused(tmp_path: Path, field: str) -> None:
    registry_path = _write_registry(tmp_path)
    with pytest.raises(tool.PromotionError, match=field):
        _promote(tmp_path, registry_path, **{field: "   "})
