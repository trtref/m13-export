"""Rule #59 — unit tests for `tools/check_recommended_mission_parity.py`
(Rule #14 cross-format parity + Rule #38 honest enum validation, J-MIS.2.5).

The gate validates every rocket's ``recommended_mission:`` block (in
``web/public/data/rocket_models/<id>/rocket_properties.yaml``) against
(a) the mission schema literal enums (status, launch.mode, acceptance.metric),
(b) physical envelope bounds (target.range_m >= 0, launch.attitude_deg in
[-90, 90], success_radius_m > 0), and (c) the JSON sidecar's mirror block
(the JSON is generated, never hand-edited). Skip-when-absent — a rocket
without the block is a PASS.

The 5 mandatory test cases per Rule #59:
 1. negative — invalid status enum / non-finite target / out-of-range
    launch.attitude / invalid acceptance.metric are each flagged.
 2. positive — a fully-populated, enum-clean, in-envelope block passes.
 3. allow-list — skip-when-absent: a rocket without the block yields
    checked=0, no violations (matches the J-MIS incremental landing plan).
 4. edge — non-dict block, missing sub-blocks, non-bool within_envelope,
    empty scan root, and YAML/JSON parity divergences all produce
    deterministic errors.
 5. smoke — the gate's CLI runs against the live SSOT and exits 0 or 1.
"""
from __future__ import annotations

import importlib.util
import json
import math
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_recommended_mission_parity.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location(
        "check_recommended_mission_parity", GATE_PATH
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


def _clean_block() -> dict:
    """A schema-complete, enum-clean, in-envelope ``recommended_mission``
    block."""
    return {
        "status": "pass",
        "regime": "ground-launched tactical anti-armor",
        "target": {"range_m": 2500.0, "cross_m": 50.0, "altitude_m": 0.0},
        "launch": {"mode": "ground", "elevation_deg": 30.0},
        "acceptance": {
            "metric": "intercept",
            "success_radius_m": 5.0,
            "within_envelope": True,
        },
    }


# ---------------------------------------------------------------------------
# 1. Negative — invalid enums / non-finite numbers / out-of-bound launch
# ---------------------------------------------------------------------------


def test_negative_invalid_status_enum_detected(gate) -> None:
    """``status`` outside {pass, partial, fail} is a Rule #38 violation."""
    block = _clean_block()
    block["status"] = "great_success"
    errors = gate.validate_block("test_rocket", block)
    assert any("status" in e and "great_success" in e for e in errors), errors


def test_negative_non_finite_target_range_detected(gate) -> None:
    """``target.range_m = inf`` is rejected (Rule #12 finiteness)."""
    block = _clean_block()
    block["target"]["range_m"] = math.inf
    errors = gate.validate_block("test_rocket", block)
    assert any(
        "target.range_m must be a finite number" in e for e in errors
    ), errors


def test_negative_negative_target_range_detected(gate) -> None:
    """``target.range_m < 0`` is rejected (Rule #32 envelope — horizontal
    range is never negative)."""
    block = _clean_block()
    block["target"]["range_m"] = -100.0
    errors = gate.validate_block("test_rocket", block)
    assert any("target.range_m must be >= 0" in e for e in errors), errors


def test_negative_launch_attitude_out_of_envelope_detected(gate) -> None:
    """``launch.elevation_deg`` outside [-90, 90] is rejected
    (Rule #32 envelope — a launch elevation is bounded)."""
    block = _clean_block()
    block["launch"]["elevation_deg"] = 120.0
    errors = gate.validate_block("test_rocket", block)
    assert any(
        "launch.elevation_deg must be a finite number in [-90, 90]" in e
        for e in errors
    ), errors


def test_negative_air_launch_missing_release_state_detected(gate) -> None:
    block = _clean_block()
    block["launch"] = {
        "mode": "air",
        "elevation_deg": 0.0,
        "carrier_altitude_m": 8000.0,
        "carrier_speed_mps": 280.0,
    }
    errors = gate.validate_block("test_rocket", block)
    assert any("launch.carrier_heading_deg" in error for error in errors)
    assert any("launch.drop_delay_s" in error for error in errors)


def test_positive_complete_air_release_state_passes(gate) -> None:
    block = _clean_block()
    block["launch"] = {
        "mode": "air",
        "elevation_deg": 0.0,
        "carrier_altitude_m": 8000.0,
        "carrier_speed_mps": 280.0,
        "carrier_heading_deg": 0.0,
        "carrier_pitch_deg": 0.0,
        "carrier_bank_deg": 0.0,
        "release_pitch_offset_deg": 0.0,
        "release_heading_offset_deg": 0.0,
        "release_separation_mps": 0.0,
        "drop_delay_s": 0.0,
    }
    assert gate.validate_block("test_rocket", block) == []


def test_negative_invalid_acceptance_metric_detected(gate) -> None:
    """``acceptance.metric`` outside {intercept, cep} is rejected."""
    block = _clean_block()
    block["acceptance"]["metric"] = "miss_distance"
    errors = gate.validate_block("test_rocket", block)
    assert any(
        "acceptance.metric" in e and "miss_distance" in e for e in errors
    ), errors


def test_negative_invalid_launch_mode_detected(gate) -> None:
    """``launch.mode`` outside {ground, air, ship} is rejected."""
    block = _clean_block()
    block["launch"]["mode"] = "submarine"
    errors = gate.validate_block("test_rocket", block)
    assert any("launch.mode" in e and "submarine" in e for e in errors), errors


# ---------------------------------------------------------------------------
# 2. Positive — clean block passes silently
# ---------------------------------------------------------------------------


def test_positive_clean_block_returns_no_errors(gate) -> None:
    """The schema-complete, enum-clean, in-envelope block produces zero
    errors."""
    assert gate.validate_block("test_rocket", _clean_block()) == []


def test_positive_first_diff_equal_trees_returns_none(gate) -> None:
    """YAML/JSON parity: int/float equal natively → no diff reported."""
    yaml_block = {"target": {"range_m": 2500.0}, "list": [1.0, 2.0]}
    json_block = {"target": {"range_m": 2500}, "list": [1, 2]}
    assert gate.first_diff(yaml_block, json_block) is None


# ---------------------------------------------------------------------------
# 3. Allow-list — skip-when-absent
# ---------------------------------------------------------------------------


def test_allow_list_skip_when_absent_yields_zero_checked(gate, tmp_path: Path) -> None:
    """A rocket whose YAML has no ``recommended_mission`` block is
    skipped by ``run()`` (checked=0, no violations)."""
    rocket_dir = tmp_path / "web" / "public" / "data" / "rocket_models" / "blank_rocket"
    rocket_dir.mkdir(parents=True)
    (rocket_dir / "rocket_properties.yaml").write_text(
        yaml.safe_dump({"meta": {"id": "blank_rocket"}}), encoding="utf-8"
    )
    checked, violations = gate.run(tmp_path)
    assert checked == 0
    assert violations == []


# ---------------------------------------------------------------------------
# 4. Edge — non-dict, missing sub-blocks, parity divergence, empty root
# ---------------------------------------------------------------------------


def test_edge_non_dict_block_returns_single_error(gate) -> None:
    """A block that's a list / string is invalid at the root."""
    errors = gate.validate_block("rocket_x", [1, 2, 3])
    assert len(errors) == 1
    assert "rocket_x" in errors[0] and "mapping" in errors[0]


def test_edge_missing_target_block_detected(gate) -> None:
    """When ``target`` is absent, the gate produces the documented
    'block missing or not a mapping' error."""
    block = _clean_block()
    del block["target"]
    errors = gate.validate_block("rocket_x", block)
    assert any("target block missing" in e for e in errors), errors


def test_edge_non_bool_within_envelope_detected(gate) -> None:
    """``within_envelope`` MUST be a bool (Rule #14 typing). A string
    or int is flagged."""
    block = _clean_block()
    block["acceptance"]["within_envelope"] = "yes"  # not a bool
    errors = gate.validate_block("rocket_x", block)
    assert any(
        "acceptance.within_envelope must be a bool" in e for e in errors
    ), errors


def test_edge_zero_success_radius_rejected(gate) -> None:
    """``success_radius_m = 0`` is rejected — a positive grading radius
    is required."""
    block = _clean_block()
    block["acceptance"]["success_radius_m"] = 0.0
    errors = gate.validate_block("rocket_x", block)
    assert any(
        "acceptance.success_radius_m must be a positive number" in e
        for e in errors
    ), errors


def test_edge_empty_scan_root_no_crash(gate, tmp_path: Path) -> None:
    """An empty ``--base`` (no rocket_models dir at all) yields no
    rockets + no violations."""
    checked, violations = gate.run(tmp_path)
    assert checked == 0
    assert violations == []


def test_edge_check_parity_detects_missing_sidecar(gate, tmp_path: Path) -> None:
    """If the ``.json`` sidecar is missing, ``check_parity`` reports the
    expected file path (not a Python OSError)."""
    yaml_path = tmp_path / "rocket_properties.yaml"
    yaml_path.write_text(
        yaml.safe_dump({"recommended_mission": _clean_block()}), encoding="utf-8"
    )
    errors = gate.check_parity("test_rocket", _clean_block(), yaml_path)
    assert any("sidecar not found" in e for e in errors), errors


def test_edge_check_parity_equal_yaml_and_json_returns_no_errors(gate, tmp_path: Path) -> None:
    """When both files exist and the blocks match, ``check_parity``
    returns []."""
    block = _clean_block()
    yaml_path = tmp_path / "rocket_properties.yaml"
    yaml_path.write_text(yaml.safe_dump({"recommended_mission": block}), encoding="utf-8")
    json_path = tmp_path / "rocket_properties.json"
    json_path.write_text(json.dumps({"recommended_mission": block}), encoding="utf-8")
    assert gate.check_parity("test_rocket", block, yaml_path) == []


# ---------------------------------------------------------------------------
# 5. Smoke — gate CLI runs against the live SSOT
# ---------------------------------------------------------------------------


def test_smoke_live_repo_run_does_not_crash() -> None:
    """The blocking CLI exits cleanly on the production SSOT."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--check"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=60,
    )
    assert result.returncode in (0, 1), (
        f"check_recommended_mission_parity crashed:\n"
        f"--- STDOUT ---\n{result.stdout}\n"
        f"--- STDERR ---\n{result.stderr}"
    )
    assert "Traceback" not in result.stderr
    assert "recommended_mission parity gate" in result.stdout
