# SPDX-License-Identifier: Apache-2.0
"""J-CAT-CONTROL.1-CONTRACT-GATE — catalog control completeness gate tests.

CATALOG_CONTROL_COMPLETENESS_PLAN.md Phase 1 acceptance:

  * ``completeness: full`` cannot leave pitch/yaw or moment_max_* implicit —
    a missing operator field FAILS with a message naming the rocket + field,
  * broadcast + contradicting per-axis produces a warning,
  * expert families require pinned_zero (present, exactly 0) or
    expert_excluded (with a reason),
  * declared ``inherits_cpp_default`` fields are allowed in ``full``
    (the declared-default tier, plan §3),
  * the live repo catalog passes the gate (Qabthah1 classified
    ``not_applicable`` — its verified stack is three-loop, J-M130-SITE-ALT-FIX),
  * rockets WITHOUT a contract are report-only (never blocking) — Phase 1
    item 3 rollout policy.

Rule #59 (test-the-tester): these tests exercise the GATE, both through the
pure ``evaluate_contract`` core and through the CLI ``--base`` sandbox path.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from m13_py.server.control_contract import (
    PID_CASCADE_CPP_DEFAULTS,
    evaluate_contract,
    materialize_full_tuning,
)

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "tools" / "check_catalog_control_completeness.py"


def _full_block(**overrides) -> dict:
    """A minimal recommended_gnc block with a FULL pid-cascade contract."""
    tuning = materialize_full_tuning(
        {"kp_roll": 0.0, "ki_roll": 0.0, "kd_roll": 0.0, "k_att_roll": 0.0}
    )
    block = {
        "derived": True,
        "status": "pass",
        "control": "pid-cascade",
        "control_tuning": tuning,
        "control_tuning_contract": {
            "controller": "pid-cascade",
            "completeness": "full",
            "inherits_cpp_default": [],
            "expert_policy": {
                "kaw_att_back_calc": "pinned_zero",
                "kaw_back_calc": "pinned_zero",
                # J-ALPHA-AUTH — the aero/geometry inputs are catalog-DERIVED
                # at runtime (Rule #37), never hand-authored; the contract
                # requires this family declared expert_excluded with a reason
                # (mirrors the live catalog shape, e.g. aim9_lite).
                "alpha_auth_aero": {
                    "policy": "expert_excluded",
                    "reason": "derived at runtime from the airframe aero "
                              "tables (Rule #37); API-only override",
                },
            },
        },
    }
    block.update(overrides)
    return block


# ---------------------------------------------------------------------------
# 1. Happy path + the two declared provenance tiers.
# ---------------------------------------------------------------------------
def test_full_contract_with_all_fields_passes() -> None:
    violations, warnings, classification = evaluate_contract(_full_block(), "rx")
    assert violations == []
    assert classification == "full"


def test_declared_inherits_cpp_default_is_allowed_in_full() -> None:
    block = _full_block()
    del block["control_tuning"]["omega_lpf_alpha"]
    block["control_tuning_contract"]["inherits_cpp_default"] = ["omega_lpf_alpha"]
    violations, _w, classification = evaluate_contract(block, "rx")
    assert violations == []
    assert classification == "full"


# ---------------------------------------------------------------------------
# 2. Negative: implicit-default-gap fails naming rocket + field (plan item 4).
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("field", ["kp_pitch", "moment_max_pitch", "omega_cmd_max"])
def test_deleting_an_operator_field_fails_naming_it(field: str) -> None:
    block = _full_block()
    del block["control_tuning"][field]
    violations, _w, classification = evaluate_contract(block, "myrocket")
    assert any("myrocket" in v and f"'{field}'" in v for v in violations), violations
    assert classification == "partial"


def test_inherits_declaration_cannot_shadow_an_authored_field() -> None:
    block = _full_block()
    block["control_tuning_contract"]["inherits_cpp_default"] = ["kp_pitch"]
    violations, _w, _c = evaluate_contract(block, "rx")
    assert any("BOTH" in v and "'kp_pitch'" in v for v in violations)


def test_unknown_tuning_key_is_a_violation() -> None:
    """A typo silently falls to a C++ default — the exact gap the plan forbids."""
    block = _full_block()
    block["control_tuning"]["kp_pich"] = 0.3  # typo
    violations, _w, _c = evaluate_contract(block, "rx")
    assert any("'kp_pich'" in v for v in violations)


# ---------------------------------------------------------------------------
# 3. Broadcast policy (plan item 5).
# ---------------------------------------------------------------------------
def test_broadcast_contradicted_by_per_axis_warns() -> None:
    block = _full_block()
    block["control_tuning"]["pid_kp"] = 9.0  # contradicts kp_roll=0.0
    _v, warnings, _c = evaluate_contract(block, "rx")
    assert any("pid_kp" in w and "kp_roll" in w for w in warnings)


def test_broadcast_covers_its_axes_for_completeness() -> None:
    block = _full_block()
    for axis in ("pitch", "yaw", "roll"):
        del block["control_tuning"][f"ki_{axis}"]
    block["control_tuning"]["pid_ki"] = 0.05
    violations, _w, classification = evaluate_contract(block, "rx")
    assert violations == []
    assert classification == "full"


# ---------------------------------------------------------------------------
# 4. Expert policy.
# ---------------------------------------------------------------------------
def test_pinned_zero_requires_exact_zero() -> None:
    block = _full_block()
    block["control_tuning"]["kaw_back_calc_pitch"] = 0.5
    violations, _w, _c = evaluate_contract(block, "rx")
    assert any("kaw_back_calc_pitch" in v and "pinned_zero" in v for v in violations)


def test_expert_excluded_requires_reason_and_absence() -> None:
    block = _full_block()
    for f in ("kaw_back_calc_roll", "kaw_back_calc_pitch", "kaw_back_calc_yaw"):
        del block["control_tuning"][f]
    block["control_tuning_contract"]["expert_policy"]["kaw_back_calc"] = "expert_excluded"
    violations, _w, _c = evaluate_contract(block, "rx")
    assert any("requires a recorded reason" in v for v in violations)

    block["control_tuning_contract"]["expert_policy"]["kaw_back_calc"] = {
        "policy": "expert_excluded",
        "reason": "back-calc unreachable on this airframe",
    }
    violations, _w, classification = evaluate_contract(block, "rx")
    assert violations == []
    assert classification == "full"


def test_missing_expert_policy_fails_in_full() -> None:
    block = _full_block()
    del block["control_tuning_contract"]["expert_policy"]
    violations, _w, _c = evaluate_contract(block, "rx")
    assert any("expert_policy" in v for v in violations)


# ---------------------------------------------------------------------------
# 5. Controller scoping (Rule #104) + contract mismatch.
# ---------------------------------------------------------------------------
def test_non_contracted_controller_is_not_applicable() -> None:
    block = {"status": "pass", "control": "lqr"}
    violations, _w, classification = evaluate_contract(block, "rx")
    assert violations == []
    assert classification == "not_applicable"


def test_contract_controller_mismatch_is_a_violation() -> None:
    block = _full_block()
    block["control_tuning_contract"]["controller"] = "lqr"
    violations, _w, _c = evaluate_contract(block, "rx")
    assert any("does not match" in v for v in violations)


def test_legacy_block_without_contract_classifies_partial() -> None:
    block = {
        "status": "pass",
        "control": "pid-cascade",
        "control_tuning": {"kp_roll": 0.0},
    }
    violations, _w, classification = evaluate_contract(block, "rx")
    assert violations == []          # report-only — no contract declared
    assert classification == "partial"


def test_no_tuning_at_all_classifies_reference_defaulted() -> None:
    block = {"status": "pass", "control": "pid-cascade"}
    _v, _w, classification = evaluate_contract(block, "rx")
    assert classification == "reference_defaulted"


# ---------------------------------------------------------------------------
# 6. CLI end-to-end (Rule #59): sandbox catalog + the live repo.
# ---------------------------------------------------------------------------
def _write_sandbox(tmp_path: Path, block: dict) -> Path:
    rocket_dir = tmp_path / "web" / "public" / "data" / "rocket_models" / "rx"
    rocket_dir.mkdir(parents=True)
    (rocket_dir / "rocket_properties.yaml").write_text(
        yaml.safe_dump({"recommended_gnc": block}), encoding="utf-8"
    )
    return tmp_path


def _run_gate(base: Path) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(GATE), "--json", "--base", str(base)],
        capture_output=True, text=True,
    )
    return proc.returncode, json.loads(proc.stdout)


def test_cli_fails_loud_on_broken_full_contract(tmp_path: Path) -> None:
    block = _full_block()
    del block["control_tuning"]["kp_pitch"]
    base = _write_sandbox(tmp_path, block)
    code, report = _run_gate(base)
    assert code == 1
    assert any("'kp_pitch'" in v for v in report["violations"])


def test_cli_passes_complete_sandbox(tmp_path: Path) -> None:
    base = _write_sandbox(tmp_path, _full_block())
    code, report = _run_gate(base)
    assert code == 0
    assert report["rockets"]["rx"]["classification"] == "full"


def test_live_repo_catalog_passes_gate_and_qabthah1_is_full() -> None:
    code, report = _run_gate(ROOT)
    assert code == 0, report["violations"]
    # J-CTRL-ALT-HOLD-MIGRATION (2026-07-10, Rule #104): Qabthah1's stack runs
    # control=pid-cascade with a FULL completeness contract (every operator
    # field authored + the relocated altitude-hold PID feature). Supersedes the
    # three-loop `not_applicable` pin.
    assert report["rockets"]["Qabthah1"]["controller"] == "pid-cascade"
    assert report["rockets"]["Qabthah1"]["classification"] == "full"
    assert report["rockets"]["Qabthah1"]["has_contract"] is True
    assert report["rockets"]["Qabthah1"]["missing_fields"] == []
