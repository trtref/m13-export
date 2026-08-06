# SPDX-License-Identifier: Apache-2.0
"""Contract tests for the J-MIS.2.5 recommended_mission CI gates.

Locks the behaviour of:
  * ``tools/check_recommended_mission_parity.py``    — schema / enum / JSON-parity
  * ``tools/check_recommended_mission_validated.py`` — Rule #38 acceptance honesty
    (in-envelope + verified)

The two gate scripts live in ``tools/`` and are not a package, so they are
loaded by file path (the same importlib pattern the gates use — avoids
PYTHONPATH assumptions and the heavy m13_py.server __init__).

@req SR-DSN-MIS-CAMPAIGN-001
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


parity = _load_tool("check_recommended_mission_parity")
validated = _load_tool("check_recommended_mission_validated")


def good_block() -> dict:
    """A fully-valid recommended_mission block (M-A homing-intercept shape)."""
    return {
        "derived": True,
        "derived_at": "2026-06-01T00:00:00Z",
        "derived_by": "tools/mission_design_campaign.py",
        "status": "pass",
        "archetype": "homing_intercept",
        "regime": "intercept",
        "target": {"range_m": 1500.0, "cross_m": 0.0, "altitude_m": 450.0},
        "launch": {"mode": "ground", "elevation_deg": 40.0, "azimuth_deg": 0.0},
        "acceptance": {
            "metric": "intercept",
            "miss_m": 3.2,
            "success_radius_m": 10.0,
            "within_envelope": True,
        },
    }


# ── parity gate: (a)-(e) schema validation ───────────────────────────────────
def test_parity_good_block_passes():
    assert parity.validate_block("r_good", good_block()) == []


def test_parity_bad_regime_and_metric_fail():
    block = good_block()
    block["regime"] = ""                       # (b) empty string, not allowed
    block["acceptance"]["metric"] = "guess"    # (e) not in {intercept, cep}
    errors = parity.validate_block("r_bad", block)
    assert any("regime" in e for e in errors)
    assert any("metric=" in e for e in errors)


def test_parity_geometry_and_launch_checks_fail():
    block = good_block()
    block["status"] = "maybe"                       # not in {pass,partial,fail}
    block["target"]["range_m"] = -5.0               # range must be >= 0
    block["launch"]["mode"] = "submarine"           # not in {ground,air,ship}
    block["launch"]["elevation_deg"] = 120.0         # out of [-90, 90]
    block["acceptance"]["success_radius_m"] = 0      # not > 0
    block["acceptance"]["within_envelope"] = "yes"   # not a bool
    errors = parity.validate_block("r_eng", block)
    assert any("status=" in e for e in errors)
    assert any("target.range_m" in e for e in errors)
    assert any("launch.mode=" in e for e in errors)
    assert any("elevation_deg" in e for e in errors)
    assert any("success_radius_m" in e for e in errors)
    assert any("within_envelope" in e for e in errors)


# ── validated gate: Rule #38 acceptance honesty (in-envelope + verified) ──────
def test_validated_good_block_passes():
    assert validated.validate_acceptance("r_good", good_block()) == []


def test_validated_missing_acceptance_fails():
    block = good_block()
    del block["acceptance"]
    errors = validated.validate_acceptance("r_no_acc", block)
    assert errors, "a saved mission without an acceptance block must fail (Rule #38)"
    assert any("acceptance" in e for e in errors)


def test_validated_out_of_envelope_fails():
    block = good_block()
    block["acceptance"]["within_envelope"] = False   # honest but not recommendable
    errors = validated.validate_acceptance("r_oob", block)
    assert any("within_envelope" in e for e in errors)


# ── end-to-end over a sandbox tree: YAML ↔ JSON parity + skip-when-absent ─────
def _write_rocket(base: Path, rid: str, yaml_block: dict, json_block: dict) -> None:
    d = base / "web" / "public" / "data" / "rocket_models" / rid
    d.mkdir(parents=True, exist_ok=True)
    (d / "rocket_properties.yaml").write_text(
        yaml.safe_dump({"meta": {"id": rid}, "recommended_mission": yaml_block}),
        encoding="utf-8",
    )
    (d / "rocket_properties.json").write_text(
        json.dumps({"meta": {"id": rid}, "recommended_mission": json_block}, indent=2),
        encoding="utf-8",
    )


def test_parity_e2e_matched_yaml_json_passes(tmp_path: Path):
    _write_rocket(tmp_path, "r1", good_block(), good_block())
    assert parity.main(["--base", str(tmp_path), "--check"]) == 0


def test_parity_e2e_json_drift_fails(tmp_path: Path):
    drifted = good_block()
    drifted["target"]["range_m"] = 9999.0  # sidecar disagrees with the YAML
    _write_rocket(tmp_path, "r1", good_block(), drifted)
    assert parity.main(["--base", str(tmp_path), "--check"]) == 1
    # ...and --report downgrades the same drift to advisory (exit 0).
    assert parity.main(["--base", str(tmp_path), "--report"]) == 0


def test_both_gates_skip_when_absent(tmp_path: Path):
    # An empty SSOT tree (no recommended_mission blocks) is a PASS for both gates.
    (tmp_path / "web" / "public" / "data" / "rocket_models").mkdir(parents=True)
    assert parity.main(["--base", str(tmp_path), "--check"]) == 0
    assert validated.main(["--base", str(tmp_path), "--check"]) == 0


def test_validated_e2e_out_of_envelope_fails(tmp_path: Path):
    block = good_block()
    block["acceptance"]["within_envelope"] = False
    _write_rocket(tmp_path, "r1", block, block)
    assert validated.main(["--base", str(tmp_path), "--check"]) == 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
