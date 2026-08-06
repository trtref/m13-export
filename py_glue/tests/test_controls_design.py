"""three-loop "design from aero" — synthesis + endpoint + intercept acceptance.

J-R7.CH7.15. Locks the generic airframe-matched autopilot designer:

  1. design_three_loop() extracts each airframe's short-period model from its
     OWN catalog tables and synthesises stable, positive, finite gains;
  2. it is deterministic (Rule #20) — same preset → bit-identical gains;
  3. POST /api/controls/design/three-loop returns the gains + provenance, with
     404 (unknown preset) / 422 (non-designable | bad params) fail-loud paths;
  4. ACCEPTANCE (Rule #5 / #17 / #19): the designed gains, fed straight back
     into /api/runs, INTERCEPT a reasonable target (miss ≪ ballistic) — the
     end-to-end proof that "design from aero" produces a flyable autopilot;
  5. generic across the fleet (Rule #23): a 12.7 kg tail ATGM and a 576 kg
     Mach-3 canard both design without hardcoding and both beat ballistic.

@req SR-CTL-DESIGN-AERO-001
"""
from __future__ import annotations

import math

import pytest
from fastapi.testclient import TestClient

from m13_py.server import controls_design as cd
from m13_py.server.app import create_app

_PRIMARY = "Qabthah1"  # validated tail-finned ATGM (the Rule #5 vertical slice)


@pytest.fixture(scope="module")
def client():
    return TestClient(create_app())


def _miss(client, preset, control_params, tgt, *, dur=18.0, ctrl="three-loop",
          alloc="fins"):
    body = {
        "preset": preset, "dt": 0.01, "duration": dur,
        "stop_on_ground_impact": True, "guidance_backend": "pn",
        "control_backend": ctrl, "allocation_backend": alloc,
        "guidance_params": {"pn_gain": 4.0},
        "target_pose": {"position_ned": tgt, "velocity_ned": [0, 0, 0],
                        "moving": False},
    }
    if control_params is not None:
        body["control_params"] = control_params
    r = client.post("/api/runs", json=body)
    assert r.status_code == 200, r.text
    m = r.json().get("miss") or {}
    return m.get("miss_distance_m") or m.get("min_range_m")


def _design_cp(d):
    """Map a ThreeLoopDesign → control_params dict for /api/runs."""
    return {
        "three_loop_k_a": d.k_a, "three_loop_k_q": d.k_q,
        "three_loop_k_d": d.k_d, "three_loop_k_roll": d.k_roll,
        "three_loop_moment_max": list(d.moment_max),
    }


# ---------------------------------------------------------------------------
# 1. synthesis produces sensible, physical gains
# ---------------------------------------------------------------------------
class TestSynthesis:
    def test_signed_static_alpha_slope_uses_positive_branch(self):
        # Signed static tables may intentionally have an even/asymmetric CM
        # (e.g. canard data). Fitting both branches through the origin would
        # cancel the slope and disagree with the C++ runtime's 0→+alpha slope.
        slope = cd._static_alpha_slope_per_rad(
            [-2.0, 0.0, 2.0], [-1.0, 0.0, -1.0])
        assert slope == pytest.approx(-1.0 / math.radians(2.0))

    def test_qabthah1_gains_physical(self):
        d = cd.design_three_loop(_PRIMARY)
        assert d.k_a > 0 and math.isfinite(d.k_a)
        assert d.k_q > 0 and d.k_d > 0 and d.k_roll > 0
        assert len(d.moment_max) == 3
        assert all(m > 0 and math.isfinite(m) for m in d.moment_max)
        af = d.airframe
        assert af.classification == "stable"          # tail ATGM, Cm_α<0
        assert af.response_type == "non_minimum_phase"  # tail fins, Cm_δ<0
        assert af.cm_alpha_per_rad < 0
        assert af.cm_delta_per_rad < 0
        assert af.velocity_mps > 1.0 and af.q_bar_pa > 0

    def test_deterministic(self):
        # Rule #20: identical inputs → bit-identical gains across calls.
        a = cd.design_three_loop(_PRIMARY)
        b = cd.design_three_loop(_PRIMARY)
        assert (a.k_a, a.k_q, a.k_d, a.k_roll, a.moment_max) == (
            b.k_a, b.k_q, b.k_d, b.k_roll, b.moment_max)

    def test_targets_scale_gains(self):
        # A higher loop_gain ⇒ a larger outer gain K_a (knob actually wired).
        lo = cd.design_three_loop(_PRIMARY, loop_gain=1.0)
        hi = cd.design_three_loop(_PRIMARY, loop_gain=4.0)
        assert hi.k_a > lo.k_a * 1.5


# ---------------------------------------------------------------------------
# 2. endpoint contract + fail-loud paths
# ---------------------------------------------------------------------------
class TestEndpoint:
    def test_returns_gains_and_provenance(self, client):
        r = client.post("/api/controls/design/three-loop",
                        json={"preset": _PRIMARY})
        assert r.status_code == 200, r.text
        d = r.json()
        for k in ("three_loop_k_a", "three_loop_k_q", "three_loop_k_d",
                  "three_loop_k_roll", "three_loop_moment_max"):
            assert k in d
        assert len(d["three_loop_moment_max"]) == 3
        assert d["airframe"]["classification"] == "stable"
        assert d["airframe"]["response_type"] == "non_minimum_phase"

    def test_unknown_preset_404(self, client):
        r = client.post("/api/controls/design/three-loop",
                        json={"preset": "no_such_rocket_xyz"})
        assert r.status_code == 404

    def test_bad_targets_422(self, client):
        r = client.post("/api/controls/design/three-loop",
                        json={"preset": _PRIMARY, "zeta_inner": 99.0})
        assert r.status_code == 422

    def test_extra_field_forbidden(self, client):
        r = client.post("/api/controls/design/three-loop",
                        json={"preset": _PRIMARY, "bogus": 1})
        assert r.status_code == 422


class TestAttitudeDesignEndpoint:
    """J-R7.CH7.16/.17 — /api/controls/design/attitude exposes the
    design-from-aero gains the attitude family (LQR/MPC/H∞/SMC) actually runs
    with, so the wizard can show a "this is what runs" panel (Rule #16/#36).
    Wire-level (FastAPI TestClient, no mock — Rule #14)."""

    @pytest.mark.parametrize("controller", [
        "lqr", "linear-mpc", "h-infinity", "sliding-mode-control"])
    def test_returns_gains_provenance_and_authority(self, client, controller):
        r = client.post("/api/controls/design/attitude",
                        json={"preset": _PRIMARY, "controller": controller})
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["controller"] == controller
        assert len(d["gains"]) >= 1
        for g in d["gains"]:
            assert {"label", "value", "unit"} == set(g)
        # The headline fix: real fin authority, NOT the crippling {0.5,5,5} cap.
        assert len(d["moment_max"]) == 3
        assert d["moment_max"][1] > 20.0, "pitch authority must be the real ~48 N·m"
        assert d["airframe"]["classification"] == "stable"
        assert d["airframe"]["iyy_kgm2"] > 0.0

    def test_linear_controllers_are_validated(self, client):
        for controller in ("lqr", "linear-mpc", "h-infinity"):
            d = client.post("/api/controls/design/attitude",
                            json={"preset": _PRIMARY, "controller": controller}).json()
            assert d["intercept_status"] == "validated"
            assert d["warnings"] == []

    def test_smc_is_honestly_partial(self, client):
        # Rule #36 — SMC is improved-not-fixed; the panel must say so.
        d = client.post("/api/controls/design/attitude",
                        json={"preset": _PRIMARY,
                              "controller": "sliding-mode-control"}).json()
        assert d["intercept_status"] == "partial"
        assert any("not reliably intercept" in w for w in d["warnings"])

    def test_lqr_gains_match_user_described_shape(self, client):
        # The exact transparency the user asked for: "LQR Q=2/0.1, moment_max≈48".
        d = client.post("/api/controls/design/attitude",
                        json={"preset": _PRIMARY, "controller": "lqr"}).json()
        labels = {g["label"]: g["value"] for g in d["gains"]}
        assert labels["Q attitude"] == pytest.approx(2.0, abs=1e-6)
        assert labels["Q rate"] == pytest.approx(0.1, abs=1e-6)

    def test_unknown_preset_404(self, client):
        r = client.post("/api/controls/design/attitude",
                        json={"preset": "no_such_rocket_xyz", "controller": "lqr"})
        assert r.status_code == 404

    def test_bad_controller_422(self, client):
        r = client.post("/api/controls/design/attitude",
                        json={"preset": _PRIMARY, "controller": "pid-cascade"})
        assert r.status_code == 422

    def test_extra_field_forbidden(self, client):
        r = client.post("/api/controls/design/attitude",
                        json={"preset": _PRIMARY, "controller": "lqr", "bogus": 1})
        assert r.status_code == 422


# ---------------------------------------------------------------------------
# 3. ACCEPTANCE — designed gains actually intercept (Rule #5 / #17 / #19)
# ---------------------------------------------------------------------------
class TestInterceptAcceptance:
    def test_designed_gains_intercept_primary(self, client):
        """The headline proof: aero-designed gains turn a ballistic flyby into
        a near-direct hit in the full 6-DOF sim (end-to-end, not a unit math
        check). [60,0,-1000] is inside Qabthah1's guidance-active envelope.
        """
        d = cd.design_three_loop(_PRIMARY)
        tgt = [60.0, 0.0, -1000.0]
        designed = _miss(client, _PRIMARY, _design_cp(d), tgt)
        ballistic = _miss(client, _PRIMARY, None, tgt,
                          ctrl="passthrough", alloc="ballistic-passthrough")
        assert designed < 5.0, (
            f"aero-designed gains did not intercept: miss={designed:.2f} m "
            f"(target offset 60 m)")
        assert designed < ballistic * 0.25, (
            f"homing barely helped: designed={designed:.2f} vs "
            f"ballistic={ballistic:.2f}")

    def test_designed_via_endpoint_intercepts(self, client):
        """Round-trip: gains from the ENDPOINT (not the in-proc call) fly."""
        dj = client.post("/api/controls/design/three-loop",
                         json={"preset": _PRIMARY}).json()
        cp = {k: dj[k] for k in (
            "three_loop_k_a", "three_loop_k_q", "three_loop_k_d",
            "three_loop_k_roll", "three_loop_moment_max")}
        miss = _miss(client, _PRIMARY, cp, [100.0, 0.0, -1200.0])
        assert miss < 8.0, f"endpoint gains missed: {miss:.2f} m"


# ---------------------------------------------------------------------------
# 4. generalisation across the fleet (Rule #23) — not hardcoded for Qabthah1
# ---------------------------------------------------------------------------
class TestGeneralisation:
    CANARD = "rocket_canard_single_ba_siker_n"  # 576 kg Mach-3 canard

    def test_canard_designs_without_error(self):
        d = cd.design_three_loop(self.CANARD)
        # canard ⇒ Cm_δ>0 ⇒ minimum-phase; gains scale with the huge inertia.
        assert d.airframe.response_type == "minimum_phase"
        assert d.k_q > 100.0  # large-Iyy airframe ⇒ large rate gain
        assert all(m > 0 for m in d.moment_max)

    def test_canard_homing_beats_ballistic(self, client):
        d = cd.design_three_loop(self.CANARD)
        tgt = [150.0, 0.0, -14000.0]  # in this fast missile's coast envelope
        designed = _miss(client, self.CANARD, _design_cp(d), tgt, dur=35.0)
        ballistic = _miss(client, self.CANARD, None, tgt, dur=35.0,
                          ctrl="passthrough", alloc="ballistic-passthrough")
        assert designed < ballistic - 10.0, (
            f"canard homing did not help: designed={designed:.1f} vs "
            f"ballistic={ballistic:.1f}")
