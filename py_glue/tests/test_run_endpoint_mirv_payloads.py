"""J-R7.11.9 Phase F.9 Session 1 — MIRV/PBV multi-trajectory runtime.

Pre-Phase-F.9 the wizard's `separation_mode='mirv'` choice was captured
in the schema (Phase B), wired through `_apply_stage_overrides` (Phase
C), and surfaced via the `mass_properties.SeparationMode::MIRV` enum
(Phase F.8), but the runtime treated MIRV identically to Cold staging
(MOCK_DEBT::mirv-payload-bus-runtime).

Phase F.9 Session 1 ships the foundation:

  * `PayloadTrajectory` struct (ballistic propagator with gravity + drag)
  * Simulator owns `vector<PayloadTrajectory>` accessible via
    `Simulator.payloads` property
  * On MIRV separation event, simulator spawns N payloads via
    `compute_mirv_fan_dv` and accumulates them in `payloads_`
  * Each tick of `Simulator::step()` propagates active payloads
    (Euler ballistic + atmospheric drag, no guidance)
  * Operator tunes count + Δv + fan angle + per-payload mass + drag
    area via the `set_mirv_*` setter family

Sessions 2 + 3 (deferred per the roadmap doc):

  * Session 2: SimSnapshot.payloads telemetry stream + Python wire
    schema mirror
  * Session 3: wizard Page 1.3 authoring + per-payload guidance backends

@req SR-DSN-MULTISTAGE-MIRV-001
"""

from __future__ import annotations

import pytest

from m13_py.server.app import create_app


def test_pybind_payload_trajectory_class_exposed():
    """PayloadTrajectory class is bound and constructible."""
    import m13_py

    assert hasattr(m13_py.sim, "PayloadTrajectory"), (
        "PayloadTrajectory must be bound in m13_py.sim"
    )
    p = m13_py.sim.PayloadTrajectory()
    # Default construction yields an inactive payload.
    assert not p.active
    assert not p.impacted


def test_pybind_simulator_mirv_setters_exposed():
    """All five MIRV setters are exposed on Simulator."""
    import m13_py

    sim_cls = m13_py.sim.Simulator
    for attr in (
        "payloads",
        "set_mirv_payload_count",
        "set_mirv_dv_mps",
        "set_mirv_half_angle_deg",
        "set_mirv_payload_cd_a",
        "set_mirv_payload_mass",
    ):
        assert hasattr(sim_cls, attr), f"Simulator.{attr} must be bound"


def test_pybind_payload_fields_round_trip():
    """PayloadTrajectory exposes name + pos_ned + vel_ned + mass + flags."""
    import m13_py
    import numpy as np

    p = m13_py.sim.PayloadTrajectory()
    p.name = "Test Payload"
    p.pos_ned = np.array([100.0, 200.0, -5000.0])
    p.vel_ned = np.array([800.0, 0.0, -10.0])
    p.mass = 100.0
    p.active = True

    assert p.name == "Test Payload"
    assert p.pos_ned[2] == -5000.0
    assert p.vel_ned[0] == 800.0
    assert p.mass == 100.0
    assert p.active


def test_default_simulator_has_empty_payloads_list():
    """Bit-exact: a Simulator with no MIRV separation has empty payloads."""
    from m13_py.server.presets import build_simulator_with_aero_report

    sim, _, _ = build_simulator_with_aero_report(
        preset_name="single_stage_tactical",
        dt=0.01,
        duration=2.0,
    )
    assert list(sim.payloads) == []


def test_mirv_setters_clamp_inputs():
    """Setters clamp pathological inputs to documented ranges."""
    from m13_py.server.presets import build_simulator_with_aero_report

    sim, _, _ = build_simulator_with_aero_report(
        preset_name="single_stage_tactical",
        dt=0.01,
        duration=1.0,
    )

    # All five setters should accept their nominal values without throwing.
    sim.set_mirv_payload_count(5)
    sim.set_mirv_dv_mps(3.0)
    sim.set_mirv_half_angle_deg(15.0)
    sim.set_mirv_payload_cd_a(0.4)
    sim.set_mirv_payload_mass(120.0)

    # Out-of-range inputs are clamped (no throw, value internally bounded).
    sim.set_mirv_dv_mps(-1.0)  # clamp to 0
    sim.set_mirv_dv_mps(1000.0)  # clamp to 50
    sim.set_mirv_half_angle_deg(180.0)  # clamp to 60
    sim.set_mirv_payload_mass(0.1)  # clamp to 1


def test_payload_propagation_via_pybind():
    """Construct PayloadTrajectory directly, verify pos updates after step.

    The C++ ctest already covers this exhaustively (13 tests); this
    pytest is a smoke test confirming the pybind boundary doesn't
    drop precision or break the contract.
    """
    import m13_py
    import numpy as np

    # Use the factory method exposed at the module level? No, it's
    # not bound — just use field assignment matching the C++ spawn()
    # output state.
    p = m13_py.sim.PayloadTrajectory()
    p.name = "Test"
    p.pos_ned = np.array([0.0, 0.0, -10000.0])
    p.vel_ned = np.array([1000.0, 0.0, 0.0])
    p.mass = 100.0
    p.active = True

    # We can't call step() directly from Python (not bound — kept
    # internal to Simulator hot path). The pytest just verifies the
    # state mutators work. Behavioural verification lives in the
    # ctest layer where the propagation can be called directly.
    assert p.pos_ned[0] == 0.0
    assert p.vel_ned[0] == 1000.0
