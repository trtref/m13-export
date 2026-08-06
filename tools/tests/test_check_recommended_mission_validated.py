"""Rule #59 — unit tests for `tools/check_recommended_mission_validated.py`
(Rule #38 honesty / J-MIS.2.5).

The gate asserts that every rocket carrying a ``recommended_mission:``
block also carries an honest, in-envelope ``acceptance:`` sub-block with
(1) a valid ``metric`` (intercept / cep), (2) a finite ``success_radius_m``,
AND (3) ``within_envelope == true``. A recorded out-of-envelope mission may
exist with ``within_envelope: false``, but it MUST NOT be presented as the
rocket's recommended default — that would advertise an unreachable mission
to the operator (Rule #38 honesty hole).

The 5 mandatory test cases per Rule #59:
 1. negative — missing acceptance / invalid metric / non-finite
    success_radius_m / within_envelope != true are each flagged.
 2. positive — a clean in-envelope acceptance passes silently.
 3. allow-list — skip-when-absent: a rocket without the block yields
    checked=0, no violations.
 4. edge — non-dict block, non-dict acceptance, malformed YAML in the
    scan tree are handled with deterministic errors.
 5. smoke — the gate's CLI runs against the live SSOT and exits 0 or 1.
"""
from __future__ import annotations

import importlib.util
import math
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_recommended_mission_validated.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location(
        "check_recommended_mission_validated", GATE_PATH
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
    """A schema-complete + in-envelope ``recommended_mission`` block."""
    return {
        "status": "pass",
        "regime": "ground-launched tactical",
        "target": {"range_m": 2500.0, "cross_m": 50.0, "altitude_m": 0.0},
        "launch": {"mode": "ground", "attitude_deg": 30.0},
        "acceptance": {
            "metric": "intercept",
            "success_radius_m": 5.0,
            "within_envelope": True,
        },
    }


# ---------------------------------------------------------------------------
# 1. Negative — missing / invalid / out-of-envelope acceptance
# ---------------------------------------------------------------------------


def test_negative_missing_acceptance_block_detected(gate) -> None:
    """A block with no ``acceptance:`` sub-block is flagged with the
    Rule #38 honesty message."""
    block = _clean_block()
    del block["acceptance"]
    errors = gate.validate_acceptance("test_rocket", block)
    assert len(errors) == 1
    msg = errors[0]
    assert "test_rocket" in msg and "no acceptance block" in msg
    assert "Rule #38" in msg


def test_negative_invalid_metric_detected(gate) -> None:
    """``metric`` outside {intercept, cep} is rejected."""
    block = _clean_block()
    block["acceptance"]["metric"] = "miss_distance"
    errors = gate.validate_acceptance("test_rocket", block)
    assert any(
        "acceptance.metric" in e and "miss_distance" in e for e in errors
    ), errors


def test_negative_non_finite_success_radius_detected(gate) -> None:
    """``success_radius_m = NaN/inf`` is rejected (Rule #12 finiteness)."""
    block = _clean_block()
    block["acceptance"]["success_radius_m"] = math.nan
    errors = gate.validate_acceptance("test_rocket", block)
    assert any(
        "acceptance.success_radius_m must be a finite number" in e
        for e in errors
    ), errors


def test_negative_within_envelope_false_detected(gate) -> None:
    """``within_envelope: false`` is the Rule #38 violation that
    motivated this gate — a saved recommended mission MUST be inside
    the rocket's envelope."""
    block = _clean_block()
    block["acceptance"]["within_envelope"] = False
    errors = gate.validate_acceptance("test_rocket", block)
    assert any(
        "within_envelope must be true" in e and "Rule #38" in e
        for e in errors
    ), errors


def test_negative_within_envelope_missing_detected(gate) -> None:
    """An acceptance block without ``within_envelope`` at all is
    treated the same as ``False`` (the flag must be present + true)."""
    block = _clean_block()
    del block["acceptance"]["within_envelope"]
    errors = gate.validate_acceptance("test_rocket", block)
    assert any("within_envelope must be true" in e for e in errors), errors


# ---------------------------------------------------------------------------
# 2. Positive — clean in-envelope acceptance passes silently
# ---------------------------------------------------------------------------


def test_positive_clean_block_returns_no_errors(gate) -> None:
    """The schema-complete + in-envelope acceptance produces zero
    errors."""
    assert gate.validate_acceptance("test_rocket", _clean_block()) == []


def test_positive_cep_metric_with_envelope_true_accepted(gate) -> None:
    """``metric: cep`` (ballistic CEP grading) is equally valid when
    in-envelope."""
    block = _clean_block()
    block["acceptance"] = {
        "metric": "cep",
        "success_radius_m": 35.0,
        "within_envelope": True,
    }
    assert gate.validate_acceptance("test_rocket", block) == []


# ---------------------------------------------------------------------------
# 3. Allow-list — skip-when-absent
# ---------------------------------------------------------------------------


def test_allow_list_rocket_without_block_is_skipped(gate, tmp_path: Path) -> None:
    """A rocket whose YAML has no ``recommended_mission`` block yields
    checked=0, no violations."""
    rocket_dir = tmp_path / "web" / "public" / "data" / "rocket_models" / "blank"
    rocket_dir.mkdir(parents=True)
    (rocket_dir / "rocket_properties.yaml").write_text(
        yaml.safe_dump({"meta": {"id": "blank"}}), encoding="utf-8"
    )
    checked, violations = gate.run(tmp_path)
    assert checked == 0
    assert violations == []


# ---------------------------------------------------------------------------
# 4. Edge — non-dict, non-dict acceptance, malformed YAML, empty root
# ---------------------------------------------------------------------------


def test_edge_non_dict_block_returns_single_error(gate) -> None:
    """A block that's a list / string is invalid at the root."""
    errors = gate.validate_acceptance("rocket_x", "not_a_dict")
    assert len(errors) == 1
    assert "rocket_x" in errors[0] and "mapping" in errors[0]


def test_edge_non_dict_acceptance_returns_single_error(gate) -> None:
    """A block with ``acceptance: <not a dict>`` is treated as 'no
    acceptance block' (the same Rule #38 violation)."""
    block = _clean_block()
    block["acceptance"] = ["intercept", "miss"]  # list, not dict
    errors = gate.validate_acceptance("rocket_x", block)
    assert len(errors) == 1
    assert "no acceptance block" in errors[0]


def test_edge_empty_scan_root_no_crash(gate, tmp_path: Path) -> None:
    """An empty ``--base`` (no rocket_models dir at all) yields no
    rockets + no violations."""
    checked, violations = gate.run(tmp_path)
    assert checked == 0
    assert violations == []


def test_edge_malformed_yaml_in_scan_tree_surfaces_violation(gate, tmp_path: Path) -> None:
    """If a rocket's YAML file is malformed, the gate logs the parse
    error as a deterministic violation rather than crashing the run."""
    rocket_dir = tmp_path / "web" / "public" / "data" / "rocket_models" / "broken"
    rocket_dir.mkdir(parents=True)
    (rocket_dir / "rocket_properties.yaml").write_text(
        "recommended_mission: {[: broken yaml\n",
        encoding="utf-8",
    )
    checked, violations = gate.run(tmp_path)
    assert any("could not parse YAML" in v for v in violations), violations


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
        f"check_recommended_mission_validated crashed:\n"
        f"--- STDOUT ---\n{result.stdout}\n"
        f"--- STDERR ---\n{result.stderr}"
    )
    assert "Traceback" not in result.stderr
    assert "recommended_mission validated gate" in result.stdout
