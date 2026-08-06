# SPDX-License-Identifier: Apache-2.0
"""Contract tests for the J-GNC.2.5 recommended_gnc CI gates.

Locks the behaviour of:
  * ``tools/check_recommended_gnc_parity.py``    — backend-id / enum / JSON-parity
  * ``tools/check_recommended_gnc_validated.py`` — Rule #38 acceptance honesty

The two gate scripts live in ``tools/`` and are not a package, so they are
loaded by file path (the same importlib pattern the gates use for the enum
module — avoids PYTHONPATH assumptions and the heavy m13_py.server __init__).

@req SR-DSN-GNC-CAMPAIGN-001
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOLS = _REPO_ROOT / "tools"


def _load_tool(name: str):
    path = _TOOLS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


parity = _load_tool("check_recommended_gnc_parity")
validated = _load_tool("check_recommended_gnc_validated")
VALID = parity.load_valid_ids()


def good_block() -> dict:
    """A fully-valid recommended_gnc block (A1 homing shape)."""
    return {
        "derived": True,
        "derived_at": "2026-06-01T00:00:00Z",
        "derived_by": "tools/gnc_design_campaign.py",
        "status": "pass",
        "navigation": "ekf15",
        "control": "three-loop",
        "allocation": "fins",
        "guidance": {"boost": "pn", "coast": "pn", "terminal": "pn"},
        "actuator_model": {
            "has_tvc": False,
            "has_rcs": False,
            "rcs_config": None,
            "fin_servo_model": {
                "tau_servo_s": 0.025,
                "delta_max_deg": 15.0,
                "delta_min_deg": -15.0,
                "rate_max_dps": 300.0,
            },
        },
        "engagement": {
            "launch_pitch_deg": 40.0,
            "target_ned": [1500.0, 0.0, -450.0],
            "success_radius_m": 10.0,
        },
        "acceptance": {
            "intercept": "pass",
            # F-7 closure (J-F7.ACCEPTANCE-MISS-RENAME): canonical
            # field name is `miss_m` post-J-F7 — the validator gate
            # below (`validate_acceptance`) accepts only this name and
            # surfaces a rename hint when the legacy `min_range_m` is
            # still present.
            "miss_m": 3.2,
            "gain_margin_db": 8.0,
            "phase_margin_deg": 45.0,
        },
    }


def ballistic_block() -> dict:
    """An A7 unguided-artillery block using the three design-time sentinels."""
    block = good_block()
    block.update(
        navigation="truth",
        control="passthrough",                 # sentinel, not in gnc_generated.py
        allocation="ballistic-passthrough",    # sentinel
        guidance={"boost": "pitch-program", "coast": "ballistic", "terminal": None},
    )
    return block


# ── parity gate: (a)-(d) schema/enum validation ──────────────────────────────
def test_parity_good_block_passes():
    assert parity.validate_block("r_good", good_block(), VALID) == []


def test_parity_bad_backend_id_fails():
    block = good_block()
    block["control"] = "not-a-real-controller"
    errors = parity.validate_block("r_bad", block, VALID)
    assert errors, "an invalid control backend id must be reported"
    assert any("control=" in e for e in errors)


def test_parity_design_time_sentinels_accepted():
    # Regression guard: the bare enum lacks ballistic / passthrough /
    # ballistic-passthrough, so without the augmentation A7/A9 rockets
    # (bm21_lite, iskander_lite) would false-fail.
    assert parity.validate_block("bm21_like", ballistic_block(), VALID) == []


def test_parity_engagement_and_status_checks_fail():
    block = good_block()
    block["status"] = "maybe"                          # not in {pass,partial,fail}
    block["engagement"]["target_ned"] = [1.0, 2.0]     # length 2, not 3
    block["engagement"]["success_radius_m"] = 0        # not > 0
    errors = parity.validate_block("r_eng", block, VALID)
    assert any("status=" in e for e in errors)
    assert any("target_ned" in e for e in errors)
    assert any("success_radius_m" in e for e in errors)


def test_parity_guidance_tuning_bounds_fail():
    block = good_block()
    block["guidance_tuning"] = {
        "pn_gain": 2.0,
        "accel_cmd_max": -1.0,
        "los_rate_filter_cutoff_hz": 5.0,
    }
    errors = parity.validate_block("r_guidance_tuning", block, VALID)
    assert any("guidance_tuning.pn_gain" in e for e in errors)
    assert any("guidance_tuning.accel_cmd_max" in e for e in errors)


def test_parity_actuator_model_bounds_fail():
    block = good_block()
    block["actuator_model"] = {
        "has_tvc": "yes",
        "has_rcs": False,
        "rcs_config": [],
        "fin_servo_model": {
            "tau_servo_s": 0.0,
            "delta_max_deg": 15.0,
            "delta_min_deg": 0.0,
            "rate_max_dps": -1.0,
        },
    }
    errors = parity.validate_block("r_actuator_model", block, VALID)
    assert any("actuator_model.has_tvc" in e for e in errors)
    assert any("actuator_model.rcs_config" in e for e in errors)
    assert any("fin_servo_model.tau_servo_s" in e for e in errors)
    assert any("fin_servo_model.delta_min_deg" in e for e in errors)
    assert any("fin_servo_model.rate_max_dps" in e for e in errors)


# ── validated gate: Rule #38 acceptance honesty ──────────────────────────────
def test_validated_good_block_passes():
    assert validated.validate_acceptance("r_good", good_block()) == []


def test_validated_missing_acceptance_fails():
    block = good_block()
    del block["acceptance"]
    errors = validated.validate_acceptance("r_no_acc", block)
    assert errors, "a saved combo without an acceptance block must fail (Rule #38)"
    assert any("acceptance" in e for e in errors)


def test_validated_non_finite_miss_fails():
    """F-7: validator rejects a non-finite `miss_m` (Rule #38)."""
    block = good_block()
    block["acceptance"]["miss_m"] = None
    errors = validated.validate_acceptance("r_inf", block)
    assert any("miss_m" in e for e in errors)


def test_validated_legacy_min_range_m_fails_with_rename_hint():
    """F-7 closure (J-F7.ACCEPTANCE-MISS-RENAME, 2026-06-05) — the
    validator detects the pre-F-7 `min_range_m` field name and emits
    a rename hint (regenerate via `write_recommended_gnc.py --write`).
    This guards against a catalog YAML reverting to the legacy name
    silently passing the validator gate."""
    block = good_block()
    del block["acceptance"]["miss_m"]
    block["acceptance"]["min_range_m"] = 3.2  # legacy field name
    errors = validated.validate_acceptance("r_legacy", block)
    assert any("legacy acceptance.min_range_m" in e for e in errors), errors
    assert any("write_recommended_gnc.py" in e for e in errors), errors


# ── end-to-end: YAML ↔ JSON parity over a sandbox tree ───────────────────────
def _write_rocket(base: Path, rid: str, yaml_block: dict, json_block: dict) -> None:
    d = base / "web" / "public" / "data" / "rocket_models" / rid
    d.mkdir(parents=True, exist_ok=True)
    (d / "rocket_properties.yaml").write_text(
        yaml.safe_dump({"meta": {"id": rid}, "recommended_gnc": yaml_block}),
        encoding="utf-8",
    )
    (d / "rocket_properties.json").write_text(
        json.dumps({"meta": {"id": rid}, "recommended_gnc": json_block}, indent=2),
        encoding="utf-8",
    )


def test_parity_e2e_matched_yaml_json_passes(tmp_path: Path):
    _write_rocket(tmp_path, "r1", good_block(), good_block())
    assert parity.main(["--base", str(tmp_path), "--check"]) == 0


def test_parity_e2e_json_drift_fails(tmp_path: Path):
    drifted = good_block()
    drifted["navigation"] = "ukf15"  # sidecar disagrees with the YAML
    _write_rocket(tmp_path, "r1", good_block(), drifted)
    assert parity.main(["--base", str(tmp_path), "--check"]) == 1
    # ...and --report downgrades the same drift to advisory (exit 0).
    assert parity.main(["--base", str(tmp_path), "--report"]) == 0


def test_both_gates_skip_when_absent(tmp_path: Path):
    # An empty SSOT tree (no recommended_gnc blocks) is a PASS for both gates.
    (tmp_path / "web" / "public" / "data" / "rocket_models").mkdir(parents=True)
    assert parity.main(["--base", str(tmp_path), "--check"]) == 0
    assert validated.main(["--base", str(tmp_path), "--check"]) == 0


def test_validated_e2e_missing_acceptance_fails(tmp_path: Path):
    block = good_block()
    del block["acceptance"]
    _write_rocket(tmp_path, "r1", block, block)
    assert validated.main(["--base", str(tmp_path), "--check"]) == 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
