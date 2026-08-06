# SPDX-License-Identifier: Apache-2.0
"""Wing-lift runtime reach (Rule #16) + bit-exact wingless (Rule #20).

WING_LIFTING_SURFACE_MODELING_PLAN.md Phase D/E. Proves the wing's lifting-
surface CN/CA actually reaches the aero model the simulator ticks (not a mock),
and that a wingless airframe is bit-exact (no wing → zero increment).

Essential coverage (Rule #29):
  #2 baseline   — the Python aero injection matches the C++ wing estimator SSOT
  #6 wire-level — the catalog CN grid carries the wing lift (compute_state)
  #9 reproduce  — wing=None leaves the grid byte-identical (bit-exact)
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

m13_py = pytest.importorskip("m13_py")
from m13_py.server import presets  # noqa: E402

# Resolve from the repo root so the catalog CSV path holds regardless of cwd.
_REPO_ROOT = Path(__file__).resolve().parents[2]
LRASM_YAML = _REPO_ROOT / "web/public/data/rocket_models/lrasm_lite/rocket_properties.yaml"


def _lrasm_wing():
    p = presets.get_preset("lrasm_lite")
    assert p.wing_set is not None, "lrasm must declare a wing_set"
    return p, presets._wing_geom_from_dict(p.wing_set)


# ---------------------------------------------------------------------------
# #2 — the Python grid injection equals the C++ wing estimator (SSOT, Rule #23)
# ---------------------------------------------------------------------------
def test_wing_cn_helper_matches_cpp_ssot():
    _p, wing = _lrasm_wing()
    d_ref = 0.55
    for mach in (0.5, 0.85):
        for alpha_deg in (2.0, 5.0, 10.0):
            py_dcn = presets._wing_cn_at(wing, mach, alpha_deg, d_ref)
            cpp_dcn = m13_py.design.wing_cn_increment(
                wing, mach, math.radians(alpha_deg), d_ref
            )
            assert py_dcn == pytest.approx(cpp_dcn, rel=1e-12)
            assert py_dcn > 0.0  # a real wing adds positive normal force


# ---------------------------------------------------------------------------
# #9 — wing=None ⇒ the grid is returned untouched (bit-exact wingless)
# ---------------------------------------------------------------------------
def test_inject_wing_none_is_bit_exact():
    mach_axis = [0.5, 1.0]
    alpha_axis = [0.0, 5.0, 10.0]
    cn = [0.0, 0.42, 0.84, 0.0, 0.40, 0.80]
    ca = [0.3, 0.31, 0.33, 0.32, 0.33, 0.35]
    cm = [0.0, -0.13, -0.26, 0.0, -0.12, -0.24]
    cn_out, ca_out, cm_out = presets._inject_wing_into_grid(
        None, mach_axis, alpha_axis, cn, ca, cm, 0.55, 2.2
    )
    assert cn_out == cn and ca_out == ca and cm_out == cm  # untouched values
    # And the same lists are returned (no copy) — the cheap no-op path.
    assert cn_out is cn and ca_out is ca and cm_out is cm


def test_inject_wing_adds_lift_at_nonzero_alpha():
    _p, wing = _lrasm_wing()
    wing.incidence_deg = 0.0  # isolate the alpha-linear lift (incidence below)
    mach_axis = [0.5, 0.85]
    alpha_axis = [0.0, 5.0, 10.0]
    cn = [0.0] * 6
    ca = [0.3] * 6
    cm = [0.0] * 6
    cn_out, ca_out, cm_out = presets._inject_wing_into_grid(
        wing, mach_axis, alpha_axis, cn, ca, cm, 0.55, 2.2
    )
    # alpha=0 rows unchanged (CN ∝ alpha, zero incidence); alpha>0 rows lifted.
    assert cn_out[0] == pytest.approx(0.0)        # M0.5, a0
    assert cn_out[1] > 1.0                          # M0.5, a5
    assert cn_out[2] > cn_out[1]                    # M0.5, a10 > a5
    assert ca_out[2] > ca_out[0]                    # induced drag grows with alpha
    # J-CAH.FIX — the wing lift now also injects a CONSISTENT pitch moment:
    # zero lift at a0 ⇒ zero moment; lift at a>0 ⇒ a real moment about the CG.
    assert cm_out[0] == pytest.approx(0.0)
    assert cm_out[1] != 0.0


def test_wing_incidence_lifts_at_zero_alpha():
    """J-CAH.FIX — a wing mounted at INCIDENCE makes lift at body alpha=0 (the
    cruise-missile mechanism: the wing carries the weight without the body
    pitching to a high, untrimmable angle). incidence=0 ⇒ no lift at a0."""
    _p, wing = _lrasm_wing()
    d_ref = 0.55
    # The ALPHA-grid path stays pure alpha (incidence is NOT in it — that would
    # make a discontinuity in the symmetric |alpha| table): wing_cn_increment is
    # 0 at alpha=0 regardless of incidence.
    wing.incidence_deg = 5.0
    assert m13_py.design.wing_cn_increment(wing, 0.8, 0.0, d_ref) == pytest.approx(0.0)
    # The incidence lift rides the separate CN0 OFFSET (signed for the sim CN
    # convention: lift-up is NEGATIVE CN). 0 incidence ⇒ 0; positive ⇒ < 0.
    wing.incidence_deg = 0.0
    cn0 = m13_py.design.wing_incidence_cn0(wing, 0.8, d_ref)
    wing.incidence_deg = 5.0
    cn5 = m13_py.design.wing_incidence_cn0(wing, 0.8, d_ref)
    assert cn0 == pytest.approx(0.0)   # no incidence ⇒ no zero-alpha lift
    assert cn5 < 0.0                     # incidence makes lift UP (negative CN)


def test_wing_cm_sign_matches_cp_offset():
    """J-CAH.FIX — the injected wing moment has the right sign: a wing whose CP
    is FORWARD of the CG is destabilising (nose-up moment for +lift), AFT is
    stabilising (nose-down). _wing_cm_at = ΔCN·(x_cg − x_cp)/d_ref."""
    _p, wing = _lrasm_wing()
    wing.incidence_deg = 0.0
    d_ref = 0.55
    x_cp = m13_py.design.wing_contribution(wing, 0.8, d_ref).x_cp_m_from_nose
    cm_cg_fwd = presets._wing_cm_at(wing, 0.8, 5.0, d_ref, x_cp + 0.2)  # CG aft of CP
    cm_cg_aft = presets._wing_cm_at(wing, 0.8, 5.0, d_ref, x_cp - 0.2)  # CG fwd of CP
    assert cm_cg_fwd > 0.0   # CP fwd of CG ⇒ +lift makes nose-up (destabilising)
    assert cm_cg_aft < 0.0   # CP aft of CG ⇒ +lift makes nose-down (stabilising)


# ---------------------------------------------------------------------------
# #6 — the lift reaches the AerodynamicsModel the simulator ticks (real path)
# ---------------------------------------------------------------------------
def test_catalog_aero_carries_wing_lift():
    p, wing = _lrasm_wing()
    model_wing, rep_w = presets._make_aero(p, catalog_yaml_path=LRASM_YAML, wing=wing)
    model_none, rep_n = presets._make_aero(p, catalog_yaml_path=LRASM_YAML, wing=None)
    assert rep_w.source == "catalog_csv" == rep_n.source  # lrasm uses its CSV

    # At LEVEL flight (alpha_body = 0) the wingless body makes ~0 normal force,
    # but the fixed-incidence WING carries the weight — the winged model must
    # develop a large normal force from the incidence CN0 offset (J-CAH.FIX).
    vel = np.array([246.0, 0.0, 0.0])   # alpha_body = 0 (level)
    q_id = np.array([1.0, 0.0, 0.0, 0.0])
    args = dict(angular_velocity_body=np.zeros(3), quaternion=q_id,
                q_dyn=18000.0, rho=0.52, control_input=[0, 0, 0, 0],
                sound_speed=308.0)
    cn_w = model_wing.compute_state(velocity_ned=vel, **args).CN
    cn_n = model_none.compute_state(velocity_ned=vel, **args).CN
    assert abs(cn_n) < 0.5                       # bare body makes ~no lift at a=0
    assert abs(cn_w) > abs(cn_n) + 0.5, (        # the wing incidence makes lift
        f"wing must add substantial CN at alpha=0: wing={cn_w:.3f} none={cn_n:.3f}")
    assert cn_w < 0.0, "wing incidence lift must be UP (negative CN convention)"


# ---------------------------------------------------------------------------
# #9 — a wingless catalog rocket is bit-exact (preset.wing_set is None)
# ---------------------------------------------------------------------------
def test_wingless_rocket_has_no_wing():
    # A staple wingless fin-stabilised rocket carries no wing_set.
    for rid in ("aim9_lite", "Qabthah1"):
        try:
            p = presets.get_preset(rid)
        except Exception:
            continue
        assert p.wing_set is None, f"{rid} should be wingless (bit-exact)"
        return
    pytest.skip("no known wingless rocket available in this build")


# ---------------------------------------------------------------------------
# Phase E smoke — the full simulator builds for the winged lrasm (no crash).
# ---------------------------------------------------------------------------
def test_winged_lrasm_simulator_builds():
    # build_simulator_with_aero_report resolves the catalog from the preset
    # NAME and returns (sim, aero_report, prop_report). lrasm carries the wing
    # via preset.wing_set, so the built aero already folds the wing lift in.
    sim, aero_report, _prop = presets.build_simulator_with_aero_report(
        "lrasm_lite", duration=2.0, dt=0.01,
    )
    assert sim is not None
    assert aero_report.source in ("catalog_csv", "synthetic")


# ---------------------------------------------------------------------------
# Phase E wire-level — a wizard wing_override reaches /api/runs and bends the
# trajectory (Rule #16 reach via the real endpoint, not a mock; Rule #14).
# ---------------------------------------------------------------------------
def test_wing_override_changes_trajectory_via_api():
    from fastapi.testclient import TestClient
    from m13_py.server.app import create_app

    client = TestClient(create_app())
    base = {
        "preset": "Qabthah1",  # a wingless ATGM
        "dt": 0.01,
        "duration": 3.0,
        "history_min_dt": 0.05,
        "stop_on_ground_impact": True,
    }
    no_wing = client.post("/api/runs", json=base)
    assert no_wing.status_code == 200, no_wing.text

    winged = dict(base)
    winged["wing_override"] = {
        "count": 2,
        "root_chord_m": 0.4,
        "tip_chord_m": 0.2,
        "span_m": 0.8,
        "sweep_deg": 20.0,
        "position_from_nose_m": 0.6,
        "incidence_deg": 0.0,
    }
    wres = client.post("/api/runs", json=winged)
    assert wres.status_code == 200, wres.text

    # Adding a lifting surface must change the flight path (more lift ⇒ a
    # different final position). If the wing were ignored the runs would be
    # bit-identical — that is exactly the F12 runtime-reach gap Rule #16 guards.
    p0 = no_wing.json()["history"][-1]["pos_ned"]
    p1 = wres.json()["history"][-1]["pos_ned"]
    assert p0 != p1, "wing_override must reach the trajectory (Rule #16)"

    # And a bad wing (over-envelope span) is rejected at the wire (Rule #32).
    bad = dict(base)
    bad["wing_override"] = {"count": 2, "root_chord_m": 1.0, "span_m": 999.0}
    assert client.post("/api/runs", json=bad).status_code == 422


def test_explicit_removal_tombstone_removes_catalog_wing_via_api():
    """Deleting LRASM's inherited wing must change the executed plant."""
    from fastapi.testclient import TestClient
    from m13_py.server.app import create_app

    client = TestClient(create_app())
    base = {
        "preset": "lrasm_lite",
        "integration_frame": "flat_ned",
        "dt": 0.01,
        "duration": 3.0,
        "history_min_dt": 0.05,
        "stop_on_ground_impact": True,
    }
    inherited = client.post("/api/runs", json=base)
    removed = client.post(
        "/api/runs",
        json={**base, "wing_override": {"remove": True}},
    )

    assert inherited.status_code == 200, inherited.text
    assert removed.status_code == 200, removed.text
    assert inherited.json()["history"][-1]["pos_ned"] != removed.json()["history"][-1]["pos_ned"]

    # Null is intentionally still inheritance, not a second spelling of delete.
    inherited_null = client.post(
        "/api/runs",
        json={**base, "wing_override": None},
    )
    assert inherited_null.status_code == 200, inherited_null.text
    assert inherited_null.json()["history"][-1]["pos_ned"] == inherited.json()["history"][-1]["pos_ned"]


# ---------------------------------------------------------------------------
# J-WING-AERO-TOGGLE — aero_active flag (shape-only vs aero-active)
# ---------------------------------------------------------------------------
def test_read_wing_set_aero_active_default_and_explicit(tmp_path):
    """`_read_wing_set` defaults aero_active True (bit-exact) + honours False."""
    y = tmp_path / "default.yaml"
    y.write_text(
        "geometry:\n  wing_set:\n    count: 4\n    root_chord_m: 0.15\n"
        "    span_m: 0.23\n",
        encoding="utf-8",
    )
    ws = presets._read_wing_set(y)
    assert ws is not None and ws["aero_active"] is True

    y2 = tmp_path / "shape_only.yaml"
    y2.write_text(
        "geometry:\n  wing_set:\n    count: 4\n    root_chord_m: 0.15\n"
        "    span_m: 0.23\n    aero_active: false\n",
        encoding="utf-8",
    )
    ws2 = presets._read_wing_set(y2)
    assert ws2 is not None and ws2["aero_active"] is False


def test_wing_shape_only_skips_aero_injection_via_api():
    """J-WING-AERO-TOGGLE — a SHAPE-ONLY wing (aero_active=False) must NOT bend
    the trajectory (its aero is assumed already in the base deck), while an
    aero-active wing does. Proves the runtime gate at the real endpoint (not a
    mock; Rule #16 reach + Rule #34 no double-count)."""
    from fastapi.testclient import TestClient
    from m13_py.server.app import create_app

    client = TestClient(create_app())
    base = {
        "preset": "aim9_lite",  # a wingless base
        "dt": 0.01,
        "duration": 3.0,
        "history_min_dt": 0.05,
        "stop_on_ground_impact": True,
    }
    no_wing = client.post("/api/runs", json=base)
    assert no_wing.status_code == 200, no_wing.text
    wing = {
        "count": 2,
        "root_chord_m": 0.4,
        "tip_chord_m": 0.2,
        "span_m": 0.8,
        "sweep_deg": 20.0,
        "position_from_nose_m": 1.0,
        "incidence_deg": 0.0,
    }
    active = client.post(
        "/api/runs", json={**base, "wing_override": {**wing, "aero_active": True}}
    )
    shape = client.post(
        "/api/runs", json={**base, "wing_override": {**wing, "aero_active": False}}
    )
    assert active.status_code == 200, active.text
    assert shape.status_code == 200, shape.text

    p_none = no_wing.json()["history"][-1]["pos_ned"]
    p_active = active.json()["history"][-1]["pos_ned"]
    p_shape = shape.json()["history"][-1]["pos_ned"]
    # aero-active wing bends the path away from the wingless baseline...
    assert p_active != p_none, "aero-active wing must reach the trajectory (Rule #16)"
    # ...shape-only is bit-identical to wingless (aero NOT re-injected, no double-count).
    assert p_shape == p_none, "shape-only wing must NOT change the trajectory"
