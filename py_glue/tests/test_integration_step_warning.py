"""J-R7.70 (Zarchan Ch.5 §Numerical Considerations) — the integration step
must be tied to the fastest loop time constant, not just the static envelope.

`collect_integration_step_warnings` flags dt > τ_servo/2 (RK4 rule; Ch.5's RK2
rule is τ/5). `error` severity → ships in sandbox, escalates to 422 under
`strict_physics_check`.

Unit + wire-level (FastAPI TestClient — Rule #14 / Rule #29 essential #4).

@req SR-DSN-SANDBOX-WARN-004 Rule #20 Zarchan Ch.5
"""
from __future__ import annotations

from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from m13_py.server._warnings import collect_integration_step_warnings
from m13_py.server.app import create_app
from m13_py.server.presets import build_simulator

_RULE = "rule-20-integration-step"


# ---------------------------------------------------------------------------
# Unit — the pure collector.
# ---------------------------------------------------------------------------
class TestCollector:
    def test_default_dt_passes_default_servo(self) -> None:
        # dt=0.01, τ=0.025 → max_dt=0.0125 → no warning.
        assert collect_integration_step_warnings(dt_s=0.01, tau_servo_s=None) == []

    def test_none_tau_uses_default(self) -> None:
        # τ=None → 0.025 default; dt=0.02 > 0.0125 → warns.
        out = collect_integration_step_warnings(dt_s=0.02, tau_servo_s=None)
        assert len(out) == 1 and out[0].rule == _RULE

    def test_coarse_dt_vs_fast_servo_warns(self) -> None:
        # τ=0.015 → max_dt=0.0075; dt=0.01 > 0.0075 → warns, severity error.
        out = collect_integration_step_warnings(dt_s=0.01, tau_servo_s=0.015)
        assert len(out) == 1
        w = out[0]
        assert w.severity == "error"  # → 422 under strict
        assert w.details["recommended_max_dt_s"] == pytest.approx(0.0075)
        assert w.details["tau_servo_s"] == pytest.approx(0.015)

    def test_fine_dt_passes(self) -> None:
        assert collect_integration_step_warnings(dt_s=0.005, tau_servo_s=0.015) == []

    # J-R7.72 — fold the guidance/seeker LOS-rate filter lag into the fastest mode.
    def test_fast_los_filter_binds_below_servo(self) -> None:
        # f_c = 20 Hz => tau_filter = 1/(2π·20) ≈ 0.00796 s < tau_servo 0.025
        # => max_dt = 0.00398 s. dt = 0.01 (OK vs servo) is coarse vs the filter.
        out = collect_integration_step_warnings(
            dt_s=0.01, tau_servo_s=None, los_rate_filter_cutoff_hz=20.0)
        assert len(out) == 1
        w = out[0]
        assert w.severity == "error"
        assert w.details["binding_mode"] == "LOS-rate filter lag"
        assert w.details["tau_fastest_s"] == pytest.approx(1.0 / (2 * 3.141592653589793 * 20.0), rel=1e-9)

    def test_slow_los_filter_does_not_bind(self) -> None:
        # f_c = 1 Hz => tau_filter ≈ 0.159 s ≫ tau_servo 0.025 => servo still binds;
        # dt = 0.01 ≤ tau_servo/2 = 0.0125 => no warning.
        assert collect_integration_step_warnings(
            dt_s=0.01, tau_servo_s=None, los_rate_filter_cutoff_hz=1.0) == []

    def test_none_los_filter_is_backward_compatible(self) -> None:
        # Omitting the cutoff reproduces the pre-J-R7.72 servo-only behaviour.
        assert collect_integration_step_warnings(
            dt_s=0.01, tau_servo_s=None) == []
        assert collect_integration_step_warnings(
            dt_s=0.01, tau_servo_s=None, los_rate_filter_cutoff_hz=0.0) == []

    # J-GNC-GAIN-SCHEDULING-MASTER Session 3 (§11.5) — fold the airframe
    # short-period lag τ_airframe = 1/ω_AF (design-time estimate from
    # local_plant_factory.airframe_short_period_tau_s) into the fastest mode.
    def test_stiff_airframe_binds_below_servo(self) -> None:
        # ω_AF = 200 rad/s => τ_airframe = 0.005 s < τ_servo 0.025 => max_dt =
        # 0.0025 s. dt = 0.01 (fine vs servo) is coarse vs the airframe mode.
        out = collect_integration_step_warnings(
            dt_s=0.01, tau_servo_s=None, tau_airframe_s=0.005)
        assert len(out) == 1
        w = out[0]
        assert w.severity == "error"
        assert w.details["binding_mode"] == "airframe short-period lag"
        assert w.details["tau_fastest_s"] == pytest.approx(0.005)
        assert w.details["tau_airframe_s"] == pytest.approx(0.005)

    def test_slow_airframe_does_not_bind(self) -> None:
        # ω_AF = 5 rad/s => τ_airframe = 0.2 s ≫ τ_servo => servo still binds;
        # dt = 0.01 ≤ τ_servo/2 = 0.0125 => no warning.
        assert collect_integration_step_warnings(
            dt_s=0.01, tau_servo_s=None, tau_airframe_s=0.2) == []

    def test_none_airframe_is_backward_compatible(self) -> None:
        # Omitting τ_airframe reproduces the servo+LOS-filter behaviour exactly.
        assert collect_integration_step_warnings(
            dt_s=0.01, tau_servo_s=None, tau_airframe_s=None) == []
        # A non-finite / non-positive τ_airframe is ignored (never binds).
        assert collect_integration_step_warnings(
            dt_s=0.01, tau_servo_s=None, tau_airframe_s=0.0) == []
        assert collect_integration_step_warnings(
            dt_s=0.01, tau_servo_s=None, tau_airframe_s=float("nan")) == []

    def test_airframe_from_local_plant_factory_helper(self) -> None:
        # End-to-end: the design-time helper feeds the guard (§11.5 dt/ω_AF).
        from m13_py.server.local_plant_factory import airframe_short_period_tau_s

        tau_af = airframe_short_period_tau_s("Qabthah1", 0.5, 1000.0)
        assert tau_af is not None and tau_af > 0.0
        # A dt just above τ_airframe/2 must trip the airframe-mode guard.
        coarse = tau_af  # dt = τ_airframe > τ_airframe/2 => coarse
        out = collect_integration_step_warnings(
            dt_s=coarse, tau_servo_s=1.0, tau_airframe_s=tau_af)
        assert len(out) == 1
        assert out[0].details["binding_mode"] == "airframe short-period lag"


# ---------------------------------------------------------------------------
# Wire-level — through /api/runs.
# ---------------------------------------------------------------------------
@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _payload(**overrides: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 1.0,
        "stop_on_ground_impact": True,
    }
    base.update(overrides)
    return base


def _step_warnings(body: Dict[str, Any]) -> list:
    return [w for w in body.get("warnings", []) if w.get("rule") == _RULE]


def test_default_run_no_step_warning(client: TestClient) -> None:
    r = client.post("/api/runs", json=_payload())
    assert r.status_code == 200, r.text
    assert _step_warnings(r.json()) == []


def test_coarse_dt_ships_warning_in_sandbox(client: TestClient) -> None:
    # dt=0.05 (within the static [1e-6, 0.1] envelope) but ≫ τ_default/2=0.0125.
    r = client.post("/api/runs", json=_payload(dt=0.05))
    assert r.status_code == 200, r.text  # sandbox proceeds
    w = _step_warnings(r.json())
    assert len(w) == 1 and w[0]["severity"] == "error"


def test_coarse_dt_strict_mode_422(client: TestClient) -> None:
    r = client.post(
        "/api/runs", json=_payload(dt=0.05, strict_physics_check=True)
    )
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["reason"] == "strict_physics_check_failed"


def test_fast_servo_override_flags_default_dt(client: TestClient) -> None:
    # A fast fin servo (τ=0.012 → max_dt=0.006) makes the default dt=0.01 coarse.
    r = client.post(
        "/api/runs",
        json=_payload(
            actuator_override={
                "tau_servo_s": 0.012,
                "delta_max_deg": 15.0,
                "delta_min_deg": -15.0,
                "rate_max_dps": 300.0,
            },
        ),
    )
    assert r.status_code == 200, r.text
    assert len(_step_warnings(r.json())) == 1


def test_fast_los_filter_flags_default_dt(client: TestClient) -> None:
    # J-R7.72 — a fast guidance LOS-rate filter (f_c=20 Hz → τ≈0.008 s →
    # max_dt≈0.004 s) makes the default dt=0.01 coarse, even though τ_servo
    # (0.025 → 0.0125) alone would accept it. The LOS-filter mode now binds.
    r = client.post(
        "/api/runs",
        json=_payload(
            guidance_backend="pn",
            guidance_params={"los_rate_filter_cutoff_hz": 20.0},
        ),
    )
    assert r.status_code == 200, r.text
    w = _step_warnings(r.json())
    assert len(w) == 1
    assert w[0]["details"]["binding_mode"] == "LOS-rate filter lag"


def test_default_los_filter_disabled_no_warning(client: TestClient) -> None:
    # A slow/zero LOS-filter cutoff must not bind below the servo lag.
    r = client.post(
        "/api/runs",
        json=_payload(
            guidance_backend="pn",
            guidance_params={"los_rate_filter_cutoff_hz": 1.0},
        ),
    )
    assert r.status_code == 200, r.text
    assert _step_warnings(r.json()) == []


# ---------------------------------------------------------------------------
# J-R7.72 gap (ب) — the C++/pybind path computes a dt-adequacy diagnostic at
# construction, so a direct `build_simulator` (which bypasses the server's
# collect_integration_step_warnings) is no longer blind to a τ/2-violating dt.
# ---------------------------------------------------------------------------
class TestPybindSimulatorDiagnostic:
    def test_invariant_recommended_is_half_tau(self) -> None:
        sim = build_simulator(
            "aim9_lite", dt=0.01, duration=0.1,
            stop_on_ground_impact=False, launcher_type=None)
        tau = sim.integration_step_tau_fastest_s
        assert tau > 0.0
        assert sim.integration_step_recommended_max_dt_s == pytest.approx(tau / 2.0)
        # Adequacy must be consistent with the reported τ (robust to the catalog τ).
        assert bool(sim.integration_step_adequate) == (0.01 <= tau / 2.0)

    def test_coarse_dt_flagged_inadequate(self) -> None:
        # dt = 0.09 s (just under the static 0.1 ceiling) is coarse vs any
        # tactical servo lag (τ < 0.18 s) → adequate == False.
        sim = build_simulator(
            "aim9_lite", dt=0.09, duration=0.1,
            stop_on_ground_impact=False, launcher_type=None)
        assert not sim.integration_step_adequate
        assert 0.09 > sim.integration_step_recommended_max_dt_s

    def test_fine_dt_adequate(self) -> None:
        sim = build_simulator(
            "aim9_lite", dt=0.001, duration=0.1,
            stop_on_ground_impact=False, launcher_type=None)
        assert sim.integration_step_adequate

    def test_airframe_short_period_getter_exposed_zero_pre_run(self) -> None:
        # J-R7.72.1 — the airframe short-period getter is exposed via pybind and
        # is 0 before any step develops dynamic pressure (the C++ test covers the
        # post-run > 0 value + the τ_fastest = min(τ_servo, 1/ω_af) fold-in).
        sim = build_simulator(
            "aim9_lite", dt=0.01, duration=0.1,
            stop_on_ground_impact=False, launcher_type=None)
        assert sim.airframe_short_period_peak_omega_rad_s == 0.0
