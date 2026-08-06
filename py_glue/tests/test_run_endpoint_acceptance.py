"""J-R7.68 (Rule #17) — wire-level: the 8 canonical acceptance metrics reach
``RunResponse.acceptance`` for a controller run, and are honestly ``None`` when
acceptance is not defined (open-loop / unsupported controller — Rule #36).

Closes the Rule #17 self-inconsistency surfaced in the Zarchan Ch.5 audit: the
``AcceptanceReport`` schema existed but NO run ever populated it (it was only
constructed in tests). Now ``app.py`` calls
``acceptance.compute_acceptance_report(eff_control)`` and sets
``RunResponse.acceptance``.

Proven through the live FastAPI TestClient (Rule #14 wire-level — no mock for
the schema seam; Rule #29 essential #4).

@req SR-LAUNCH-METRICS-001 Rule #17 Rule #14 Rule #36
"""
from __future__ import annotations

from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from m13_py.server.acceptance import compute_acceptance_report
from m13_py.server.app import create_app

_CANONICAL = (
    "rise_time_s",
    "settling_time_s",
    "overshoot_pct",
    "steady_state_error_pct",
    "cross_coupling_pct",
    "gain_margin_db",
    "phase_margin_deg",
    "command_to_motion_lag_ms",
)


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


_TARGET_POSE: Dict[str, Any] = {
    "position_ned": [300.0, 0.0, -200.0],
    "velocity_ned": [0.0, 0.0, 0.0],
    "moving": False,
}


def _payload(**overrides: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 3.0,
        "stop_on_ground_impact": True,
    }
    base.update(overrides)
    return base


def _assert_vehicle_margin_swap(acc: Dict[str, Any], backend: str) -> None:
    """§E.1 (J-MARGINS-MIGRATE) — a Qabthah1-lineage run swaps the canonical
    GM/PM for the RUN VEHICLE's worst-case trajectory margins, stamped with
    ``margin_source`` (Rule #90 origin coherence). The wire values are the
    vehicle truth (possibly below the project robustness floors — e.g. three-loop on
    Qabthah1 has negative PM with default gains, consistent with the
    J-CAT-PID-MIGRATION limit-cycle finding / Rule #104). The canonical
    controller-class project gates still hold on the internal synthetic plant
    (``compute_acceptance_report``) — asserted here so the class regression
    these wire tests used to pin cannot silently rot (Rule #38: re-anchor,
    never weaken)."""
    assert acc["margin_source"] == "vehicle_trajectory"
    assert acc["margin_points_swept"] >= 2
    assert isinstance(acc["gain_margin_db"], (int, float))
    assert isinstance(acc["phase_margin_deg"], (int, float))
    rep = compute_acceptance_report(backend)
    assert rep is not None
    assert rep.margin_source == "canonical"
    assert rep.gain_margin_db >= 6.0
    assert rep.phase_margin_deg >= 30.0


class TestAcceptanceProvenance:
    def test_three_loop_run_populates_acceptance(self, client: TestClient) -> None:
        """A closed-loop run with the three-loop autopilot reports all 8
        project metrics (Rule #17 — schema now populated)."""
        r = client.post(
            "/api/runs",
            json=_payload(
                navigation_backend="truth",
                guidance_backend="pn",
                control_backend="three-loop",
                allocation_backend="fins",
                target_pose=dict(_TARGET_POSE),
            ),
        )
        assert r.status_code == 200, r.text
        acc = r.json().get("acceptance")
        assert acc is not None, "three-loop run must populate acceptance"
        # The accel autopilot characterises a normal-acceleration step (Rule #36).
        assert acc["command_kind"] == "normal_accel"
        # All 8 canonical metrics present + finite (Rule #17 completeness).
        for k in _CANONICAL:
            assert k in acc, f"missing {k}"
            assert isinstance(acc[k], (int, float))
        # Jackson §VII time-domain gates (canonical class — unchanged by §E.1).
        assert acc["overshoot_pct"] <= 30.0
        assert acc["steady_state_error_pct"] <= 5.0
        assert acc["cross_coupling_pct"] <= 10.0
        # §E.1 — wire GM/PM are the VEHICLE-derived truth (stamped); the
        # canonical class gates are asserted at their own layer.
        _assert_vehicle_margin_swap(acc, "three-loop")
        # Launcher block absent (free-body run).
        assert acc.get("launcher") is None

    def test_open_loop_run_has_no_acceptance(self, client: TestClient) -> None:
        """Open-loop run (no GNC) → acceptance None (Rule #36: no fabricated
        metrics for a run with no autopilot)."""
        r = client.post("/api/runs", json=_payload())
        assert r.status_code == 200, r.text
        assert r.json().get("acceptance") is None

    # -------------------------------------------------------------------------
    # J-R7.10.2-* — per-controller acceptance + Jackson §VII threshold gates.
    #
    # Pattern: each inner-loop controller posts its `control_backend`, asserts
    # all 8 canonical metrics are populated + finite (completeness), AND asserts
    # the 5 Jackson §VII industry thresholds (robustness). Identical structure
    # so the gate-level coverage is uniform across the 7-controller acceptance
    # scope (`acceptance.py::_ATTITUDE_CONTROLLERS | _ANGULAR_ACCEL_CONTROLLERS
    # | {"three-loop"}`).
    #
    # If a controller's DEFAULT config honestly fails a threshold, the closure
    # for that controller's J-R7.10.2-X session either tunes the default OR
    # adds a `acceptance_default_below_threshold` MOCK_DEBT entry naming the
    # failing metric + remove_by_session (Rule #38: honest reporting, NEVER
    # weaken the assertion). The existing `acceptance_coverage_pending` +
    # `robustness_waiver` entries in MOCK_DEBT.yaml become redundant once the
    # corresponding test below lands (the gates take the test as precedence)
    # and should be removed in the same closure commit.
    # -------------------------------------------------------------------------

    # J-R7.10.2-CASCADE-DURATION-FIX — xfail LIFTED 2026-06-02. The earlier
    # "SS=9% structural" diagnosis was wrong (Rule #15 deep root-cause):
    # the cascade DOES close SS via its rate-loop integrator, it just
    # needs ~5× plant time constant (≈ 10 s) to do so. The original 4-second
    # harness was simply too short. The canonical override in
    # `acceptance.py::_acceptance_fields` now uses `harness_duration=20.0` →
    # 5/5 gates pass: GM=40 dB, PM=52°, OS=27%, SS=0.89%, CC=0%.
    def test_attitude_controller_populates_acceptance(
        self, client: TestClient
    ) -> None:
        """pid-cascade attitude inner loop — reports the 8 canonical metrics
        for an ATTITUDE step + meets ALL 5 Jackson §VII industry thresholds
        on the canonical pitch plant. After J-R7.10.2-CASCADE-DURATION-FIX
        (`acceptance.py::_acceptance_fields` overrides K_att=1.5 + Kd=0.05
        + harness_duration=20s to match the plant time scale), 5/5 gates
        pass: GM=40 dB, PM=52°, OS=27%%, SS=0.89%%, CC=0%%."""
        r = client.post("/api/runs", json=_payload(
            navigation_backend="truth", guidance_backend="pn",
            control_backend="pid-cascade", allocation_backend="fins",
            target_pose=dict(_TARGET_POSE),
        ))
        assert r.status_code == 200, r.text
        acc = r.json().get("acceptance")
        assert acc is not None
        assert acc["command_kind"] == "attitude"
        for k in _CANONICAL:
            assert k in acc and isinstance(acc[k], (int, float))
        assert acc["overshoot_pct"] <= 30.0
        assert acc["steady_state_error_pct"] <= 5.0
        assert acc["cross_coupling_pct"] <= 10.0
        _assert_vehicle_margin_swap(acc, "pid-cascade")

    # J-R7.10.2-LQR
    def test_lqr_attitude_populates_acceptance(self, client: TestClient) -> None:
        """LQR attitude inner loop — Jackson §VII gates on the canonical pitch
        plant (J-R7.10.2-LQR closes Rule #17 for LQR)."""
        r = client.post("/api/runs", json=_payload(
            navigation_backend="truth", guidance_backend="pn",
            control_backend="lqr", allocation_backend="fins",
            target_pose=dict(_TARGET_POSE),
        ))
        assert r.status_code == 200, r.text
        acc = r.json().get("acceptance")
        assert acc is not None
        assert acc["command_kind"] == "attitude"
        for k in _CANONICAL:
            assert k in acc and isinstance(acc[k], (int, float))
        assert acc["overshoot_pct"] <= 30.0
        assert acc["steady_state_error_pct"] <= 5.0
        assert acc["cross_coupling_pct"] <= 10.0
        _assert_vehicle_margin_swap(acc, "lqr")

    # J-R7.10.2-HINF
    def test_h_infinity_attitude_populates_acceptance(
        self, client: TestClient
    ) -> None:
        """H∞ attitude inner loop — Jackson §VII gates on the canonical pitch
        plant (J-R7.10.2-HINF closes Rule #17 for H∞)."""
        r = client.post("/api/runs", json=_payload(
            navigation_backend="truth", guidance_backend="pn",
            control_backend="h-infinity", allocation_backend="fins",
            target_pose=dict(_TARGET_POSE),
        ))
        assert r.status_code == 200, r.text
        acc = r.json().get("acceptance")
        assert acc is not None
        assert acc["command_kind"] == "attitude"
        for k in _CANONICAL:
            assert k in acc and isinstance(acc[k], (int, float))
        assert acc["overshoot_pct"] <= 30.0
        assert acc["steady_state_error_pct"] <= 5.0
        assert acc["cross_coupling_pct"] <= 10.0
        _assert_vehicle_margin_swap(acc, "h-infinity")

    # J-R7.10.2-SMC
    def test_sliding_mode_control_attitude_populates_acceptance(
        self, client: TestClient
    ) -> None:
        """Sliding-mode-control attitude inner loop — Jackson §VII gates on the
        canonical pitch plant (J-R7.10.2-SMC closes Rule #17 for SMC).
        SMC's linearised describing function is what `compute_generic_
        acceptance` characterises; the nonlinear switching authority is a
        separate Rule #19 baseline (covered elsewhere)."""
        r = client.post("/api/runs", json=_payload(
            navigation_backend="truth", guidance_backend="pn",
            control_backend="sliding-mode-control", allocation_backend="fins",
            target_pose=dict(_TARGET_POSE),
        ))
        assert r.status_code == 200, r.text
        acc = r.json().get("acceptance")
        assert acc is not None
        assert acc["command_kind"] == "attitude"
        for k in _CANONICAL:
            assert k in acc and isinstance(acc[k], (int, float))
        assert acc["overshoot_pct"] <= 30.0
        assert acc["steady_state_error_pct"] <= 5.0
        assert acc["cross_coupling_pct"] <= 10.0
        _assert_vehicle_margin_swap(acc, "sliding-mode-control")

    # J-R7.10.2-CASCADE-DURATION-FIX — xfail LIFTED 2026-06-02. Same
    # insight as pid-cascade: the LMPC was not "structurally broken", it
    # was simply asked for a steady-state answer in 4 seconds when its
    # natural convergence time on the canonical plant is ~40 seconds.
    # Re-sized canonical override (design_dt=0.05, horizon=5 → 250 ms
    # prediction window, harness_duration=40s) → 5/5 gates pass: GM=40 dB,
    # PM=98°, OS=0%, SS=0.13%, CC=0% (~50 s wall-clock).
    def test_linear_mpc_attitude_populates_acceptance(
        self, client: TestClient
    ) -> None:
        """Linear MPC attitude inner loop — Jackson §VII gates on the canonical
        pitch plant. After J-R7.10.2-CASCADE-DURATION-FIX canonical override
        (design_dt=0.05, horizon=5, harness_duration=40s — matched to the
        plant time scale), ALL 5 gates pass: GM=40 dB, PM=98°, OS=0%%,
        SS=0.13%%, CC=0%%."""
        r = client.post("/api/runs", json=_payload(
            navigation_backend="truth", guidance_backend="pn",
            control_backend="linear-mpc", allocation_backend="fins",
            target_pose=dict(_TARGET_POSE),
        ))
        assert r.status_code == 200, r.text
        acc = r.json().get("acceptance")
        assert acc is not None
        assert acc["command_kind"] == "attitude"
        for k in _CANONICAL:
            assert k in acc and isinstance(acc[k], (int, float))
        assert acc["overshoot_pct"] <= 30.0
        assert acc["steady_state_error_pct"] <= 5.0
        assert acc["cross_coupling_pct"] <= 10.0
        _assert_vehicle_margin_swap(acc, "linear-mpc")

    # J-R7.10.2-INDI — full 5-gate enforcement on the angular-accel inner
    # loop. xfail LIFTED 2026-06-02 in J-R7.10.2-INDI (Tier C closure #3):
    # raising the default `omega_dot_cutoff_hz` from 50 Hz → 500 Hz in the
    # canonical-plant override (`acceptance.py::_acceptance_fields`) brought
    # OS from 176.97% → 20.77% — all 5 Jackson §VII gates now pass. Unlike
    # pid-cascade and linear-mpc, INDI does NOT have a structural integral-
    # action gap (its incremental update provides implicit integral action),
    # so this is a pure tuning fix with no architectural follow-up.
    def test_angular_accel_controller_kind(self, client: TestClient) -> None:
        """INDI (dynamic-inversion) angular-accel inner loop — reports the 8
        canonical metrics for an angular-acceleration step (`command_kind ==
        'angular_accel'`, Rule #36) AND meets the 5 Jackson §VII industry
        thresholds on the canonical pitch plant. After J-R7.10.2-INDI
        canonical-plant override (`acceptance.py::_acceptance_fields` raises
        `omega_dot_cutoff_hz` from 50 → 500 Hz so the LPF phase-lag matches
        the 2 kHz harness sample rate), ALL 5 gates pass: GM=40 dB, PM=146°,
        OS=21%%, SS=0.01%%, CC=0%%."""
        r = client.post("/api/runs", json=_payload(
            navigation_backend="truth", guidance_backend="pn",
            control_backend="dynamic-inversion", allocation_backend="fins",
            target_pose=dict(_TARGET_POSE),
        ))
        assert r.status_code == 200, r.text
        acc = r.json().get("acceptance")
        assert acc is not None
        assert acc["command_kind"] == "angular_accel"
        for k in _CANONICAL:
            assert k in acc and isinstance(acc[k], (int, float))
        # §E.1 — INDI has no faithful continuous-time linearisation
        # (MOCK_DEBT::margins-indi-discrete-linearization), so the vehicle
        # margin swap is honestly SKIPPED: the wire keeps the canonical
        # class characterisation, stamped as such (Rule #36/#90).
        assert acc["margin_source"] == "canonical"
        assert acc["gain_margin_db"] >= 6.0
        assert acc["phase_margin_deg"] >= 30.0
        assert acc["overshoot_pct"] <= 30.0
        assert acc["steady_state_error_pct"] <= 5.0
        assert acc["cross_coupling_pct"] <= 10.0

    def test_acceptance_deterministic(self, client: TestClient) -> None:
        """Same request → bit-identical acceptance (Rule #20 / Rule #29 #9)."""
        body = _payload(
            navigation_backend="truth",
            guidance_backend="pn",
            control_backend="three-loop",
            allocation_backend="fins",
            target_pose=dict(_TARGET_POSE),
        )
        a = client.post("/api/runs", json=body).json()["acceptance"]
        b = client.post("/api/runs", json=body).json()["acceptance"]
        assert a == b
