"""J-GNC-GAIN-SCHEDULING-MASTER · Session 0 step 1 — Qabthah1 Static golden gate.

Plan: ``GAIN_SCHEDULING_MASTER_PLAN.md`` §12 Session 0 step 1 (gate G0).

This is the regression anchor for the Qabthah1 **Static catalog PID** path. It
pins three facts (Rule #36 honest KPIs, Rule #20 determinism):

  1. ``test_catalog_resolves_static_roll_off`` — the catalog projection through
     ``build_run_request()`` resolves the Static-explicit + roll-off contract
     (``gain_schedule_enabled=False``, ``kp_pitch=8.0``, all roll gains 0).
     This is the request-side documentation the golden's provenance depends on
     (the catalog drops to Static explicitly; §0.6).

  2. ``test_static_run_is_bit_identical_across_three_runs`` — the plan's
     ×3 bit-identical requirement: the same request flown three times produces
     byte-identical physics (Rule #20 — determinism is the precondition for a
     meaningful golden).

  3. ``test_static_physics_matches_frozen_golden`` — the frozen physics anchor
     (``physics_sha256`` over steps/final_time/max_altitude/peak_q/peak_g/
     phase/miss/trajectory) reproduces on this machine. Regenerate via
     ``python tools/build_qabthah1_static_golden.py`` when a DELIBERATE physics
     change lands (and re-tag provenance).

The golden is frozen on the UNIFIED air-data path (J-ATM-UNIFY Phases 0-6
closed 2026-07-14). It supersedes the provisional "pre-ATM v1" tag.

NOTE (Rule #38 honest scope): this gate freezes the Static path only. The
retired-Auto adapter now resolves an omitted ``gain_schedule_enabled`` to the
same Static path; explicit Schedule remains a separate operator choice.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import tools.build_qabthah1_static_golden as gen  # noqa: E402


@pytest.fixture(scope="module")
def frozen() -> dict:
    return gen.load_golden()


def test_catalog_resolves_static_roll_off() -> None:
    """§0.6 — the catalog projection resolves Static-explicit + roll-off."""
    from m13_py.server import scenario_run_builder
    from m13_py.server.catalog_scenarios import (
        CatalogScenarioCreate,
        build_catalog_scenario,
    )

    scenario = build_catalog_scenario(
        gen.ROCKET_ID, CatalogScenarioCreate(mode="customize")
    )
    req = scenario_run_builder.build_run_request(scenario)

    assert req.gain_schedule_enabled is False, (
        "Qabthah1 catalog must drop to Static explicitly (no control_gain_table "
        "block); a None here means the tri-state Auto hazard reached the golden."
    )
    cp = req.control_params
    assert cp is not None
    assert cp.kp_pitch == pytest.approx(8.0)
    # Zero roll authority (Cll≈0) => the roll channel is fully off; a non-zero
    # roll gain here would re-open the 2026-07-03 roll-departure class.
    assert cp.kp_roll == pytest.approx(0.0)
    assert cp.ki_roll == pytest.approx(0.0)
    assert cp.kd_roll == pytest.approx(0.0)
    assert cp.k_att_roll == pytest.approx(0.0)
    # The accepted route realizes boost altitude through the guidance law's
    # attitude alternative. The legacy direct-fin altitude loop is therefore
    # explicitly off; these zeros are executable contract, not omitted data.
    assert cp.alt_hold_ki == pytest.approx(0.0)
    assert cp.alt_hold_kd == pytest.approx(0.0)
    assert cp.alt_hold_d_term_clamp_rad == pytest.approx(0.30)
    assert cp.alt_hold_k_rate_damp == pytest.approx(0.0)


def test_static_run_is_bit_identical_across_three_runs() -> None:
    """Plan §12 Session 0 step 1 — ×3 bit-identical (Rule #20 determinism)."""
    hashes = set()
    kpis = []
    for _ in range(3):
        _, body = gen.build_static_run()
        physics = {k: body.get(k) for k in gen._PHYSICS_KEYS}
        hashes.add(gen._sha256(physics))
        kpis.append((body.get("steps"), (body.get("miss") or {}).get("min_range_m")))
    assert len(hashes) == 1, (
        f"Qabthah1 static physics is non-deterministic across 3 runs: {kpis}"
    )


def test_static_physics_matches_frozen_golden(frozen: dict) -> None:
    """The frozen physics anchor reproduces on this machine."""
    fresh = gen.build_golden()
    assert fresh["physics_sha256"] == frozen["physics_sha256"], (
        "Qabthah1 static physics drifted from the frozen golden. If this is a "
        "DELIBERATE change, regenerate via "
        "`python tools/build_qabthah1_static_golden.py` and re-tag provenance.\n"
        f"  frozen = {frozen['physics_sha256']}\n"
        f"  fresh  = {fresh['physics_sha256']}"
    )
    assert fresh["trajectory_sha256"] == frozen["trajectory_sha256"]
    assert fresh["request_contract"] == frozen["request_contract"]
    assert fresh["kpis"] == frozen["kpis"]


def test_golden_documents_static_hit(frozen: dict) -> None:
    """The frozen golden records an honest Static intercept (Rule #36)."""
    assert frozen["gain_mode"] == "static"
    assert frozen["request_contract"]["gain_schedule_enabled"] is False
    assert frozen["kpis"]["miss_hit"] is True
    assert frozen["kpis"]["miss_min_range_m"] <= 100.0
    assert frozen["kpis"]["steps"] > 50
