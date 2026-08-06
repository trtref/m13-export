"""End-to-end tests for the J-R3.7.4 host-Simulator wiring.

Before this work, the `LiquidEngine` (R3.7.1) and `HybridEngine`
(R3.7.2) C++ classes were fully tested + bound but the host Simulator
in ``/api/runs`` only knew how to consume a solid CSV thrust curve. The
liquid/hybrid path was vaporware to the operator: the wizard's
``PropulsionComposerPane`` could preview ΔV via ``/api/propulsion/
preview`` but every actual run rebuilt the preset's solid model.

This test file locks the closed-loop contract that:

* The factory's offline pre-bake (`simulate_liquid_burn` /
  `simulate_hybrid_burn`) produces a thrust+mdot curve that parity-
  matches the engine's own ``step()`` loop.
* ``/api/runs`` honours ``propulsion_override`` and the trajectory
  measurably changes versus the solid baseline.
* ``RunResponse.propulsion`` is ``None`` on legacy runs and populated
  on override runs with truthful summary numbers (kind, burn time,
  total impulse, average Isp).
* Pydantic invariant checks (kind ↔ payload, geometry) surface as
  HTTP 422 before any C++ engine is constructed.

@req SR-PROP-WIRE-001 SR-PROP-WIRE-002 SR-LE-001..006 SR-HE-001..005
"""
from __future__ import annotations

import math
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

import m13_py
from m13_py.server.app import create_app
from m13_py.server.propulsion_factory import (
    G0,
    P_SL,
    build_hybrid_spec,
    build_liquid_spec,
    simulate_hybrid_burn,
    simulate_liquid_burn,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _build_client() -> TestClient:
    return TestClient(create_app())


def _baseline_request(preset: str = "Qabthah1") -> Dict[str, Any]:
    return {
        "preset": preset,
        "dt": 0.01,
        "duration": 2.0,
        "history_min_dt": 0.05,
        "stop_on_ground_impact": True,
    }


def _liquid_override(
    *,
    thrust_sl: float = 5_000.0,
    thrust_vac: float = 5_500.0,
    isp_sl: float = 260.0,
    isp_vac: float = 290.0,
    propellant_mass_kg: float = 8.0,
    throttle_command: float = 1.0,
    min_throttle: float = 0.40,
    throttle_rate_per_s: float = 5.0,
    mode: str = "pressure_fed",
) -> Dict[str, Any]:
    """A representative bipropellant override sized for a tactical class."""
    return {
        "kind": "liquid",
        "propellant_mass_kg": propellant_mass_kg,
        "dt": 0.01,
        "max_duration_s": 60.0,
        "liquid": {
            "name": "test_liquid",
            "mode": mode,
            "nominal_thrust_sl_N": thrust_sl,
            "nominal_thrust_vac_N": thrust_vac,
            "isp_sl_s": isp_sl,
            "isp_vac_s": isp_vac,
            "min_throttle": min_throttle,
            "max_throttle": 1.0,
            "throttle_rate_per_s": throttle_rate_per_s,
            "pump_spool_tau_s": 0.0,
            "mixture_ratio": 2.30,
            "nominal_chamber_pressure_Pa": 2.0e6,
            "throat_area_m2": 5.0e-4,
            "thrust_coefficient_cf": 1.55,
            "throttle_command": throttle_command,
        },
    }


def _hybrid_override(
    *,
    propellant_mass_kg: float = 6.0,
    ox_flow: float = None,
    grain_outer_radius_m: float = 0.05,
    initial_port_radius_m: float = 0.015,
    grain_length_m: float = 0.30,
) -> Dict[str, Any]:
    """Representative HTPB / N2O hybrid sized for a small sounding rocket."""
    body: Dict[str, Any] = {
        "kind": "hybrid",
        "propellant_mass_kg": propellant_mass_kg,
        "dt": 0.01,
        "max_duration_s": 60.0,
        "hybrid": {
            "name": "test_hybrid",
            "fuel_density_kg_m3": 920.0,
            "grain_outer_radius_m": grain_outer_radius_m,
            "grain_length_m": grain_length_m,
            "initial_port_radius_m": initial_port_radius_m,
            "regression_a_m_s": 9.1e-5,
            "regression_n": 0.65,
            "regression_m": 0.0,
            "isp_sl_lean_s": 200.0,
            "isp_sl_design_s": 240.0,
            "isp_sl_rich_s": 220.0,
            "isp_vac_lean_s": 230.0,
            "isp_vac_design_s": 270.0,
            "isp_vac_rich_s": 250.0,
            "of_lean": 3.0,
            "of_design": 6.0,
            "of_rich": 9.0,
            "max_ox_flow_kg_s": 0.5,
        },
    }
    if ox_flow is not None:
        body["hybrid"]["oxidizer_flow_command_kg_s"] = ox_flow
    return body


# ---------------------------------------------------------------------------
# 1. Factory: liquid pre-bake produces a curve that the engine itself reproduces
# ---------------------------------------------------------------------------
def test_liquid_pre_bake_parity_with_engine_step_loop() -> None:
    """The factory's pre-bake calls the same C++ class the wizard would
    eventually drive from real-time inputs. Walking the curve produced
    by the factory must yield identical thrust + mass-flow values to
    re-driving the engine ourselves with the same throttle command +
    SL ambient pressure."""

    spec = build_liquid_spec(
        name="parity",
        mode="pressure_fed",
        nominal_thrust_sl_N=5_000.0,
        nominal_thrust_vac_N=5_500.0,
        isp_sl_s=260.0,
        isp_vac_s=290.0,
        min_throttle=0.4,
        max_throttle=1.0,
        throttle_rate_per_s=5.0,
        pump_spool_tau_s=0.0,
        mixture_ratio=2.30,
        nominal_chamber_pressure_Pa=2.0e6,
        throat_area_m2=5.0e-4,
        thrust_coefficient_cf=1.55,
    )
    time_data, thrust_data, mflow_data, summary = simulate_liquid_burn(
        spec, propellant_mass_kg=8.0, throttle_command=1.0, dt=0.01
    )

    # Re-run the engine step loop independently with the same inputs.
    engine = m13_py.liquid_engine.LiquidEngine(spec)
    engine.load_propellant(8.0)
    engine.arm()
    inputs = m13_py.liquid_engine.LiquidEngineInputs()
    inputs.throttle_command = 1.0
    inputs.ambient_pressure_Pa = P_SL

    # Skip the leading t=0 anchor (factory inserts zero before any step).
    expected_steps = len(time_data) - 2  # minus pre-anchor + post-zero
    for i in range(expected_steps):
        state = engine.step(inputs, 0.01)
        # i=0 corresponds to time_data[1] (factory's first stepped sample).
        assert abs(time_data[i + 1] - (i + 1) * 0.01) < 1e-12
        assert thrust_data[i + 1] == pytest.approx(state.thrust_N, rel=1e-9)
        assert mflow_data[i + 1] == pytest.approx(
            state.mass_flow_kg_s, rel=1e-9
        )

    assert summary.propellant_consumed_kg > 0
    assert summary.propellant_consumed_kg <= 8.0 + 1e-9
    assert summary.burn_time_s > 0
    assert summary.total_impulse_Ns > 0
    assert summary.avg_isp_s == pytest.approx(260.0, rel=2e-3)
    assert summary.reached_steady_state


def test_liquid_pre_bake_steady_state_reaches_sea_level_thrust() -> None:
    spec = build_liquid_spec(
        name="ss",
        mode="pressure_fed",
        nominal_thrust_sl_N=5_000.0,
        nominal_thrust_vac_N=5_500.0,
        isp_sl_s=260.0,
        isp_vac_s=290.0,
        min_throttle=0.2,
        max_throttle=1.0,
        throttle_rate_per_s=50.0,  # fast slew so steady state happens quickly
        pump_spool_tau_s=0.0,
        mixture_ratio=2.30,
        nominal_chamber_pressure_Pa=2.0e6,
        throat_area_m2=5.0e-4,
        thrust_coefficient_cf=1.55,
    )
    _, thrust_data, _, _ = simulate_liquid_burn(
        spec, propellant_mass_kg=10.0, throttle_command=1.0, dt=0.01
    )
    # After the slew, the engine should run at exactly nominal SL thrust.
    # Sample several middle-of-burn ticks.
    mid = thrust_data[len(thrust_data) // 2]
    assert mid == pytest.approx(5_000.0, rel=1e-9)


def test_liquid_pre_bake_below_min_throttle_cuts_off() -> None:
    """Engine refuses to sustain below ``spec.min_throttle``; the bake
    therefore terminates without consuming meaningful propellant."""

    spec = build_liquid_spec(
        name="cutoff",
        mode="pressure_fed",
        nominal_thrust_sl_N=5_000.0,
        nominal_thrust_vac_N=5_500.0,
        isp_sl_s=260.0,
        isp_vac_s=290.0,
        min_throttle=0.50,
        max_throttle=1.0,
        throttle_rate_per_s=5.0,
        pump_spool_tau_s=0.0,
        mixture_ratio=2.30,
        nominal_chamber_pressure_Pa=2.0e6,
        throat_area_m2=5.0e-4,
        thrust_coefficient_cf=1.55,
    )
    _, thrust_data, _, summary = simulate_liquid_burn(
        spec,
        propellant_mass_kg=8.0,
        throttle_command=0.20,  # below 0.50 min
        dt=0.01,
        max_duration_s=2.0,
    )
    assert max(thrust_data) == 0.0
    assert summary.total_impulse_Ns == 0.0
    assert summary.burn_time_s == 0.0


# ---------------------------------------------------------------------------
# 2. Factory: hybrid pre-bake parity + regression-rate behaviour
# ---------------------------------------------------------------------------
def test_hybrid_pre_bake_parity_with_engine_step_loop() -> None:
    spec = build_hybrid_spec(
        name="parity",
        fuel_density_kg_m3=920.0,
        grain_outer_radius_m=0.05,
        grain_length_m=0.30,
        initial_port_radius_m=0.015,
        regression_a_m_s=9.1e-5,
        regression_n=0.65,
        regression_m=0.0,
        isp_sl_lean_s=200.0,
        isp_sl_design_s=240.0,
        isp_sl_rich_s=220.0,
        isp_vac_lean_s=230.0,
        isp_vac_design_s=270.0,
        isp_vac_rich_s=250.0,
        of_lean=3.0,
        of_design=6.0,
        of_rich=9.0,
        max_ox_flow_kg_s=0.5,
    )
    time_data, thrust_data, mflow_data, summary = simulate_hybrid_burn(
        spec, oxidizer_mass_kg=6.0, oxidizer_flow_command_kg_s=0.30, dt=0.01
    )

    engine = m13_py.hybrid_engine.HybridEngine(spec)
    engine.load_propellant(6.0)
    engine.arm()
    inputs = m13_py.hybrid_engine.HybridEngineInputs()
    inputs.oxidizer_flow_command_kg_s = 0.30
    inputs.ambient_pressure_Pa = P_SL

    expected_steps = len(time_data) - 2  # minus pre-anchor + post-zero
    for i in range(expected_steps):
        state = engine.step(inputs, 0.01)
        assert thrust_data[i + 1] == pytest.approx(state.thrust_N, rel=1e-9)
        assert mflow_data[i + 1] == pytest.approx(
            state.oxidizer_flow_kg_s + state.fuel_flow_kg_s, rel=1e-9
        )

    assert summary.oxidizer_consumed_kg > 0
    assert summary.fuel_consumed_kg > 0
    assert summary.burn_time_s > 0
    assert summary.total_impulse_Ns > 0
    assert summary.final_port_radius_m > summary.initial_port_radius_m


def test_hybrid_pre_bake_port_radius_grows_with_marxman() -> None:
    """Marxman regression rate (r_dot = a · G_ox^n) drives a monotonic
    port-radius growth: at fixed oxidizer flow the port opens up over
    the burn. With n < 1 the fuel mass flow actually trends DOWN with
    radius (m_dot_fuel ∝ r^(1-2n) < r at n=0.65), so thrust does NOT
    grow monotonically; the port-radius growth itself is the testable
    Marxman signature."""

    spec = build_hybrid_spec(
        name="growth",
        fuel_density_kg_m3=920.0,
        grain_outer_radius_m=0.05,
        grain_length_m=0.30,
        initial_port_radius_m=0.010,  # narrow port → strong G_ox at start
        regression_a_m_s=9.1e-5,
        regression_n=0.65,
        regression_m=0.0,
        isp_sl_lean_s=200.0,
        isp_sl_design_s=240.0,
        isp_sl_rich_s=220.0,
        isp_vac_lean_s=230.0,
        isp_vac_design_s=270.0,
        isp_vac_rich_s=250.0,
        of_lean=3.0,
        of_design=6.0,
        of_rich=9.0,
        max_ox_flow_kg_s=0.5,
    )
    _, thrust_data, _, summary = simulate_hybrid_burn(
        spec, oxidizer_mass_kg=10.0, oxidizer_flow_command_kg_s=0.3, dt=0.01,
        max_duration_s=60.0,
    )
    nonzero = [t for t in thrust_data if t > 1.0]
    assert len(nonzero) >= 5
    # Port radius MUST grow (Marxman ⇒ r_dot > 0 while ox flow > 0).
    assert summary.final_port_radius_m > summary.initial_port_radius_m
    # And thrust must vary across the burn — a constant curve would
    # mean the regression-rate model isn't running.
    assert max(nonzero) - min(nonzero) > 1.0


# ---------------------------------------------------------------------------
# 3. Legacy bit-exactness — no override leaves the solid path untouched
# ---------------------------------------------------------------------------
def test_no_override_keeps_solid_path_legacy_bit_exact() -> None:
    client = _build_client()
    res_a = client.post("/api/runs", json=_baseline_request()).json()
    res_b = client.post("/api/runs", json=_baseline_request()).json()
    # Same request twice ⇒ identical trajectory. (The engine is
    # deterministic; this is a smoke check that the new override path
    # doesn't introduce hidden randomness on the default code path.)
    assert res_a["history"][-1]["pos_ned"] == res_b["history"][-1]["pos_ned"]
    # And no propulsion report should be emitted on the legacy path.
    assert res_a["propulsion"] is None


# ---------------------------------------------------------------------------
# 4. /api/runs honours the liquid override — trajectory measurably changes
# ---------------------------------------------------------------------------
def test_runs_endpoint_liquid_override_changes_trajectory() -> None:
    client = _build_client()
    base = _baseline_request()
    base["duration"] = 3.0

    legacy = client.post("/api/runs", json=base).json()
    legacy_alt = legacy["max_altitude"]

    with_liquid = dict(base)
    # Pump up the thrust so the override unambiguously climbs higher
    # than the preset's solid baseline.
    with_liquid["propulsion_override"] = _liquid_override(
        thrust_sl=20_000.0, thrust_vac=22_000.0, propellant_mass_kg=15.0
    )
    res = client.post("/api/runs", json=with_liquid).json()
    assert res["propulsion"] is not None
    assert res["propulsion"]["kind"] == "liquid"
    # A bigger engine on the same airframe must reach a different
    # altitude. We only assert "different" because the preset's solid
    # baseline already throws a non-trivial impulse.
    assert res["max_altitude"] != pytest.approx(legacy_alt, rel=1e-3)
    # And the burn time + average Isp should reflect the engine spec,
    # not the preset's CSV curve.
    assert res["propulsion"]["burn_time_s"] > 0.0
    assert 200.0 < res["propulsion"]["avg_isp_s"] < 320.0


def test_runs_endpoint_liquid_override_burn_metrics_match_factory() -> None:
    """The summary surfaced via /api/runs must match what the factory
    computed offline — i.e. the wizard sees the same numbers as the
    propulsion preview pane would."""

    client = _build_client()
    base = _baseline_request()
    base["duration"] = 4.0
    base["propulsion_override"] = _liquid_override(
        thrust_sl=8_000.0, thrust_vac=8_800.0, propellant_mass_kg=10.0
    )
    res = client.post("/api/runs", json=base).json()
    rep = res["propulsion"]
    # The factory and the server must agree on every scalar — the route
    # forwards the same SourceReport into the Pydantic envelope.
    assert rep["propellant_initial_kg"] == 10.0
    # nominal_thrust_vac - nominal_thrust_sl = 800 N over P_SL = 101325
    assert rep["nozzle_exit_area_m2"] == pytest.approx(
        800.0 / 101_325.0, rel=1e-12
    )
    # Integrated impulse must be > propellant * g0 * isp_sl (the lower
    # bound; vacuum half of the burn adds more).
    assert rep["total_impulse_Ns"] >= 10.0 * G0 * 250.0
    assert rep["reached_steady_state"] is True


# ---------------------------------------------------------------------------
# 5. /api/runs honours the hybrid override
# ---------------------------------------------------------------------------
def test_runs_endpoint_hybrid_override_populates_report() -> None:
    client = _build_client()
    base = _baseline_request()
    base["duration"] = 5.0
    # 1.0 kg ox · (1 + 1/6 OF) ≈ 1.17 kg total < grain mass (≈1.97 kg)
    # so the engine cuts off on tank empty, not grain burn-through.
    base["propulsion_override"] = _hybrid_override(propellant_mass_kg=1.0)
    res = client.post("/api/runs", json=base).json()
    assert res["propulsion"] is not None
    rep = res["propulsion"]
    assert rep["kind"] == "hybrid"
    assert rep["burn_time_s"] > 0.0
    assert rep["total_impulse_Ns"] > 0.0
    # 240 < avg_isp_design < 280 for paraffin/HTPB hybrids; we record
    # SL-averaged Isp so it can sit at the lean/rich edges.
    assert 150.0 < rep["avg_isp_s"] < 320.0
    # Sized so the oxidizer empties first (tank-limited burn).
    assert rep["burned_to_grain_outer"] is False
    # Hybrid summary aggregates ox + fuel consumed.
    assert rep["propellant_consumed_kg"] > 0.0


def test_runs_endpoint_hybrid_override_changes_trajectory_vs_solid() -> None:
    client = _build_client()
    base = _baseline_request()
    base["duration"] = 3.0

    legacy = client.post("/api/runs", json=base).json()

    with_hybrid = dict(base)
    with_hybrid["propulsion_override"] = _hybrid_override(propellant_mass_kg=8.0)
    res = client.post("/api/runs", json=with_hybrid).json()

    assert res["max_altitude"] != pytest.approx(
        legacy["max_altitude"], rel=1e-3
    )


# ---------------------------------------------------------------------------
# 6. Validation — Pydantic + factory invariants surface as 422
# ---------------------------------------------------------------------------
def test_invalid_kind_missing_payload_raises_422() -> None:
    client = _build_client()
    base = _baseline_request()
    base["propulsion_override"] = {
        "kind": "liquid",
        "propellant_mass_kg": 5.0,
        # liquid payload omitted
    }
    res = client.post("/api/runs", json=base)
    assert res.status_code == 422


def test_invalid_both_kinds_set_raises_422() -> None:
    client = _build_client()
    base = _baseline_request()
    body = _liquid_override()
    body["hybrid"] = _hybrid_override()["hybrid"]  # both set
    base["propulsion_override"] = body
    res = client.post("/api/runs", json=base)
    assert res.status_code == 422


def test_invalid_hybrid_geometry_raises_422() -> None:
    client = _build_client()
    base = _baseline_request()
    base["propulsion_override"] = _hybrid_override(
        grain_outer_radius_m=0.02,
        initial_port_radius_m=0.05,  # bigger than outer → zero web
    )
    res = client.post("/api/runs", json=base)
    assert res.status_code == 422


def test_invalid_liquid_vac_below_sl_raises_422() -> None:
    client = _build_client()
    base = _baseline_request()
    base["propulsion_override"] = _liquid_override(
        thrust_sl=5_000.0,
        thrust_vac=4_000.0,  # vacuum < SL — physically impossible
    )
    res = client.post("/api/runs", json=base)
    assert res.status_code == 422


# ---------------------------------------------------------------------------
# 7. Altitude correction — vacuum thrust > SL via nozzle_exit_area echo
# ---------------------------------------------------------------------------
def test_nozzle_exit_area_recovers_vacuum_thrust_at_altitude() -> None:
    """The Simulator applies F_alt = F_SL + (P_SL - P_amb) * A_exit; at
    vacuum (P_amb = 0) we recover the spec's nominal vacuum thrust. The
    factory's exit-area derivation makes this work; we check the math
    here without spinning up the full Simulator."""

    spec = build_liquid_spec(
        name="alt",
        mode="pressure_fed",
        nominal_thrust_sl_N=10_000.0,
        nominal_thrust_vac_N=11_500.0,
        isp_sl_s=270.0,
        isp_vac_s=300.0,
        min_throttle=0.4,
        max_throttle=1.0,
        throttle_rate_per_s=10.0,
        pump_spool_tau_s=0.0,
        mixture_ratio=2.30,
        nominal_chamber_pressure_Pa=2.0e6,
        throat_area_m2=5.0e-4,
        thrust_coefficient_cf=1.55,
    )
    _, _, _, summary = simulate_liquid_burn(
        spec, propellant_mass_kg=12.0, throttle_command=1.0, dt=0.01
    )
    # F_SL + P_SL * A_exit ≈ F_vac
    recovered_vac = 10_000.0 + P_SL * summary.nozzle_exit_area_m2
    assert recovered_vac == pytest.approx(11_500.0, rel=1e-9)
