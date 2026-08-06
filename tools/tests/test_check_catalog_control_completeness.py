"""Rule #59 tests for the catalog-control completeness gate itself."""

from __future__ import annotations

import sys
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_catalog_control_completeness as gate  # noqa: E402


def _write_catalog(root: Path, rocket_id: str, block: dict) -> None:
    path = (
        root
        / "web"
        / "public"
        / "data"
        / "rocket_models"
        / rocket_id
        / "rocket_properties.yaml"
    )
    path.parent.mkdir(parents=True)
    path.write_text(
        yaml.safe_dump({"recommended_gnc": block}, sort_keys=False),
        encoding="utf-8",
    )


def _full_block() -> dict:
    return {
        "status": "pass",
        "control": "pid-cascade",
        "control_tuning": gate.contract_mod.materialize_full_tuning({}),
        "control_tuning_contract": {
            "controller": "pid-cascade",
            "completeness": "full",
            "inherits_cpp_default": [],
            "expert_policy": {
                "kaw_att_back_calc": "pinned_zero",
                "kaw_back_calc": "pinned_zero",
                "alpha_auth_aero": {
                    "policy": "expert_excluded",
                    "reason": "derived from catalog aerodynamics at runtime",
                },
            },
        },
    }


def test_empty_catalog_is_valid(tmp_path: Path) -> None:
    assert gate.evaluate_catalog(tmp_path) == {
        "violations": [],
        "warnings": [],
        "rockets": {},
    }


def test_complete_pid_contract_passes(tmp_path: Path) -> None:
    _write_catalog(tmp_path, "rx", _full_block())
    report = gate.evaluate_catalog(tmp_path)
    assert report["violations"] == []
    assert report["rockets"]["rx"]["classification"] == "full"


def test_missing_operator_field_in_declared_contract_blocks(tmp_path: Path) -> None:
    block = _full_block()
    del block["control_tuning"]["kp_pitch"]
    _write_catalog(tmp_path, "rx", block)
    report = gate.evaluate_catalog(tmp_path)
    assert any("'kp_pitch'" in issue for issue in report["violations"])


def test_legacy_block_is_report_only(tmp_path: Path) -> None:
    _write_catalog(
        tmp_path,
        "legacy",
        {
            "status": "pass",
            "control": "pid-cascade",
            "control_tuning": {"kp_roll": 1.0},
        },
    )
    report = gate.evaluate_catalog(tmp_path)
    assert report["violations"] == []
    assert report["rockets"]["legacy"]["classification"] == "partial"


def test_non_pid_controller_is_not_applicable(tmp_path: Path) -> None:
    _write_catalog(
        tmp_path,
        "lqr",
        {"status": "pass", "control": "lqr"},
    )
    report = gate.evaluate_catalog(tmp_path)
    assert report["violations"] == []
    assert report["rockets"]["lqr"]["classification"] == "not_applicable"


def test_live_repository_passes_catalog_control_gate() -> None:
    report = gate.evaluate_catalog(ROOT)
    assert report["violations"] == [], report["violations"]
