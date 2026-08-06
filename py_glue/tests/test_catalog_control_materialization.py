# SPDX-License-Identifier: Apache-2.0
"""J-CAT-CONTROL.0-MATERIALIZE — catalog control materialization trace tests.

CATALOG_CONTROL_COMPLETENESS_PLAN.md Phase 0 acceptance:

  * the pure-Python ``PID_CASCADE_CPP_DEFAULTS`` table mirrors the LIVE
    pybind ``PIDCascadeParams`` defaults bit-exactly (Rule #14 — a C++
    default drift fails loud here, never silently re-meaning the contract),
  * a campaign-authored ``full`` pid-cascade catalog block (aim9_lite)
    materializes with every operator + expert field ``catalog``-sourced,
  * Qabthah1's block matches its CURRENT verified truth — control=three-loop
    with EMPTY control_tuning ⇒ verbatim C++ defaults (J-M130-SITE-ALT-FIX
    2026-07-04, superseding the pid-cascade-era 84.1 m recipe pins),
  * NO value from the UI/review seed (kp=1.5 / ki=0.05 / kd=0.4) leaks into
    the locked catalog reference (plan §8 risk #1),
  * synthetic partial blocks classify sources correctly (broadcast /
    per-axis / default tiers) and the materialized values match the
    production ``_apply_pid_gains`` semantics.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from m13_py.server.control_contract import (
    PID_CASCADE_ALT_HOLD_FIELDS,
    PID_CASCADE_BROADCAST_COVERS,
    PID_CASCADE_CPP_DEFAULTS,
    PID_CASCADE_EXPERT_FIELDS,
    PID_CASCADE_OPERATOR_FIELDS,
    classify_sources,
    materialize_full_tuning,
)
from m13_py.server.control_materialize import (
    materialize_pid_cascade,
    snapshot_pid_cascade,
    verify_cpp_defaults_parity,
)

ROOT = Path(__file__).resolve().parents[2]
ROCKET_ID = "Qabthah1"
# Campaign-authored pid-cascade rocket with a `full` contract — the live
# exemplar for the pid-cascade materialization assertions after Qabthah1's
# verified stack moved to three-loop (J-M130-SITE-ALT-FIX 2026-07-04).
PID_FULL_ROCKET_ID = "aim9_lite"


def _recommended_gnc(rocket_id: str) -> dict:
    yml = (
        ROOT / "web" / "public" / "data" / "rocket_models" / rocket_id
        / "rocket_properties.yaml"
    )
    raw = yaml.safe_load(yml.read_text(encoding="utf-8")) or {}
    block = raw.get("recommended_gnc")
    assert isinstance(block, dict), f"{rocket_id} must carry recommended_gnc"
    return block


def _qabthah1_recommended_gnc() -> dict:
    return _recommended_gnc(ROCKET_ID)


# ---------------------------------------------------------------------------
# 1. Rule #14 anchor — the pure-Python defaults table mirrors live C++.
# ---------------------------------------------------------------------------
def test_cpp_defaults_table_matches_live_pybind_defaults() -> None:
    verify_cpp_defaults_parity()  # raises RuntimeError naming drifted fields

    import m13_py

    live = snapshot_pid_cascade(m13_py.gnc.PIDCascadeParams())
    assert live == PID_CASCADE_CPP_DEFAULTS


def test_field_universe_is_complete_and_disjoint() -> None:
    operator = set(PID_CASCADE_OPERATOR_FIELDS)
    expert = set(PID_CASCADE_EXPERT_FIELDS)
    alt_hold = set(PID_CASCADE_ALT_HOLD_FIELDS)
    # 28 base + 4 alpha-hold-authority policy knobs (J-ALPHA-AUTH). The 11
    # control-layer altitude-hold PID knobs (J-CTRL-ALT-HOLD: 10 gains + 1
    # output-mode flag) are an OPT-IN FEATURE group — legal, defaulted,
    # materialized/reported, but NOT part of the mandatory operator set.
    assert len(PID_CASCADE_OPERATOR_FIELDS) == 32
    assert len(PID_CASCADE_EXPERT_FIELDS) == 6
    assert len(PID_CASCADE_ALT_HOLD_FIELDS) == 11
    assert not operator & expert
    assert not operator & alt_hold
    assert not expert & alt_hold
    assert set(PID_CASCADE_CPP_DEFAULTS) == operator | expert | alt_hold


# ---------------------------------------------------------------------------
# 2. Live catalog blocks — a `full` pid-cascade recipe is fully
#    catalog-authored; Qabthah1's three-loop recipe is verbatim C++ defaults.
# ---------------------------------------------------------------------------
def test_pid_full_rocket_materializes_fully_catalog_sourced() -> None:
    block = _recommended_gnc(PID_FULL_ROCKET_ID)
    assert block.get("control") == "pid-cascade"
    snap = materialize_pid_cascade(
        block.get("control_tuning"), rocket_id=PID_FULL_ROCKET_ID
    )

    for field in PID_CASCADE_OPERATOR_FIELDS + PID_CASCADE_EXPERT_FIELDS:
        info = snap["fields"][field]
        assert info["source"] == "catalog", (
            f"{field} is {info['source']!r} — an implicit-default-gap in the "
            f"locked {PID_FULL_ROCKET_ID} reference (completeness=full forbids it)"
        )


def test_pid_full_rocket_roll_channel_is_campaign_authored_off() -> None:
    """Rule #104 — tactical airframes without roll authority fly pid-cascade
    with the roll channel OFF (campaign-injected roll-off)."""
    block = _recommended_gnc(PID_FULL_ROCKET_ID)
    tuning = block.get("control_tuning") or {}
    for field in ("kp_roll", "ki_roll", "kd_roll", "k_att_roll"):
        assert tuning.get(field) == 0.0


def test_qabthah1_pid_cascade_recipe_is_full() -> None:
    """J-CTRL-ALT-HOLD-MIGRATION (2026-07-10, Rule #104) — Qabthah1 runs
    control=pid-cascade with a FULL control_tuning block: the pitch/yaw rate
    tracking gain (kp=5.0, Rule #105 sweep), roll-off (Cll≈0), and the boost
    altitude-hold PID RELOCATED from guidance into the controller
    (alt_hold_*). Supersedes the three-loop reference (miss 4.30→3.37 m)."""
    block = _qabthah1_recommended_gnc()
    assert block.get("control") == "pid-cascade"
    tuning = block.get("control_tuning") or {}
    # pitch/yaw tracking gain + roll-off
    assert tuning.get("kp_pitch") == 5.0
    assert tuning.get("kp_yaw") == 5.0
    for field in ("kp_roll", "ki_roll", "kd_roll", "k_att_roll"):
        assert tuning.get(field) == 0.0
    # relocated altitude-hold PID (the boost gains now live in control)
    assert tuning.get("alt_hold_kp_per_qbar") == 0.20
    assert tuning.get("alt_hold_ki") == 0.020
    assert tuning.get("alt_hold_kd") == 0.14
    assert tuning.get("alt_hold_d_term_clamp_rad") == 0.20
    assert tuning.get("alt_hold_k_rate_damp") == 0.09
    assert tuning.get("alt_hold_cmd_limit_rad") == 0.087
    assert tuning.get("alt_hold_direct_fin_output") is True


def test_qabthah1_carries_no_ui_seed_values() -> None:
    """Plan §8 risk #1 — the UI/review seed triple (1.5/0.05/0.4 broadcast)
    must NOT be written into the locked catalog reference."""
    tuning = _qabthah1_recommended_gnc().get("control_tuning") or {}
    for seed_key in ("pid_kp", "pid_ki", "pid_kd"):
        assert seed_key not in tuning, (
            f"{seed_key} broadcast in Qabthah1 catalog — UI seed leak"
        )
    # The seed Kp=1.5 must not appear on any rate-loop P gain.
    for axis in ("pitch", "yaw", "roll"):
        assert tuning.get(f"kp_{axis}") != 1.5


def test_qabthah1_contract_matches_pid_cascade_stack() -> None:
    """The contract names the SAME controller the block recommends (a
    mismatch would re-meaning the completeness verdict). Post the
    J-CTRL-ALT-HOLD-MIGRATION the Qabthah1 stack is pid-cascade with a FULL
    completeness contract (every operator field authored explicitly)."""
    block = _qabthah1_recommended_gnc()
    contract = block.get("control_tuning_contract")
    assert isinstance(contract, dict)
    assert contract.get("controller") == "pid-cascade"
    assert contract.get("controller") == block.get("control")
    assert contract.get("completeness") == "full"
    assert contract.get("inherits_cpp_default") == []
    policy = contract.get("expert_policy") or {}
    assert policy.get("kaw_att_back_calc", {}).get("policy") == "pinned_zero"
    assert policy.get("kaw_back_calc", {}).get("policy") == "pinned_zero"


def test_pid_full_rocket_contract_declares_full_completeness() -> None:
    contract = _recommended_gnc(PID_FULL_ROCKET_ID).get("control_tuning_contract")
    assert isinstance(contract, dict)
    assert contract.get("controller") == "pid-cascade"
    assert contract.get("completeness") == "full"
    policy = contract.get("expert_policy") or {}
    assert policy.get("kaw_att_back_calc") == "pinned_zero"
    assert policy.get("kaw_back_calc") == "pinned_zero"


# ---------------------------------------------------------------------------
# 3. Synthetic provenance classification + apply-path equivalence.
# ---------------------------------------------------------------------------
def test_classify_sources_three_tiers() -> None:
    sources = classify_sources({"pid_kp": 2.0, "kp_roll": 0.0, "ki_pitch": 0.1})
    assert sources["kp_roll"] == "catalog"           # per-axis explicit
    assert sources["kp_pitch"] == "catalog_broadcast"  # via pid_kp
    assert sources["kp_yaw"] == "catalog_broadcast"
    assert sources["ki_pitch"] == "catalog"
    assert sources["ki_yaw"] == "cpp_default"
    assert sources["kaw_back_calc_roll"] == "expert_default"


def test_materialize_matches_production_apply_semantics() -> None:
    """The live pybind materialization equals the pure-dict expansion —
    broadcast fills, per-axis overrides, defaults everywhere else."""
    tuning = {"pid_kp": 2.0, "kp_roll": 0.0, "moment_max_pitch": 12.0}
    snap = materialize_pid_cascade(tuning, rocket_id="synthetic")
    values = {f: i["value"] for f, i in snap["fields"].items()}
    assert values == materialize_full_tuning(tuning)
    # Spot-check the precedence: broadcast hit pitch/yaw, per-axis won roll.
    assert values["kp_pitch"] == 2.0
    assert values["kp_yaw"] == 2.0
    assert values["kp_roll"] == 0.0
    assert values["moment_max_pitch"] == 12.0
    assert values["moment_max_yaw"] == PID_CASCADE_CPP_DEFAULTS["moment_max_yaw"]


def test_materialize_full_tuning_broadcast_map_is_sound() -> None:
    for bkey, members in PID_CASCADE_BROADCAST_COVERS.items():
        out = materialize_full_tuning({bkey: 7.0})
        for member in members:
            assert out[member] == 7.0


def test_materialize_rejects_out_of_envelope_values() -> None:
    """Rule #32 — the materializer runs the SAME Pydantic envelope the run
    wire enforces; a catalog value outside it fails loud, not silently."""
    with pytest.raises(Exception):
        materialize_pid_cascade({"kp_pitch": -1.0}, rocket_id="synthetic")
