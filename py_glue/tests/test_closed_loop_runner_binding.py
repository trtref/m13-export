#!/usr/bin/env python3
"""Track B (J-TB.3) — pybind11 binding tests for ClosedLoopRunner.

@req SR-CTL-TB-001 SR-CTL-TB-002 SR-GUI-REF-CONTRACT-002

Covers:
    1. m13_py.sim.ClosedLoopRunner imports + factory construction
    2. step() returns True while simulating, advances tick_count
    3. run() drives the simulator to completion (history populated)
    4. Constructor rejects None backends (4 sub-asserts)
    5. RateScheduler binding round-trip
    6. py::keep_alive lifetime — backend can be garbage-collected after
       runner is constructed without crash on subsequent step()
"""
from __future__ import annotations

import gc
import math
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import m13_py  # noqa: E402

# Reuse the canonical fixture from test_simulator_parity.py.
from test_simulator_parity import (  # noqa: E402
    build_simulator,
    vertical_launch_quat,
)


def _initialize_vertical_launch(sim: "m13_py.sim.Simulator") -> None:
    sim.initialize(
        np.zeros(3),
        np.array([0.0, 0.0, -50.0]),
        vertical_launch_quat(),
        np.zeros(3),
    )


def _make_passthrough_chain():
    """Minimal GNC chain: truth nav + passthrough guidance/autopilot/alloc."""
    nav = m13_py.gnc.TruthNavigation()
    guidance = m13_py.gnc.PassthroughGuidance()
    autopilot = m13_py.gnc.PassthroughAutopilot()
    allocator = m13_py.gnc.BallisticPassthroughAllocator(np.zeros(4))
    return nav, guidance, autopilot, allocator


# ---------------------------------------------------------------------------
# 1. Imports + factory construction
# ---------------------------------------------------------------------------
def test_closed_loop_runner_imports_and_constructs():
    """The binding lands in ``m13_py.sim`` and is constructible."""
    assert hasattr(m13_py.sim, "ClosedLoopRunner")
    assert hasattr(m13_py.sim, "RateScheduler")
    assert hasattr(m13_py.sim, "RateConfig")

    sim = build_simulator(duration=0.1)
    _initialize_vertical_launch(sim)
    nav, guidance, autopilot, allocator = _make_passthrough_chain()

    runner = m13_py.sim.ClosedLoopRunner(
        sim=sim, nav=nav, guidance=guidance,
        autopilot=autopilot, allocator=allocator,
    )
    assert runner.tick_count == 0
    assert runner.last_tick_us == 0.0
    assert runner.sat_flag is False
    assert runner.uses_simulated_imu is False


def test_closed_loop_runner_accepts_imu_config():
    """J-R7.20.2 — pybind exposes runner-side SimulatedImu wiring."""
    sim = build_simulator(duration=0.1)
    _initialize_vertical_launch(sim)
    nav, guidance, autopilot, allocator = _make_passthrough_chain()

    imu_cfg = m13_py.gnc.NoisyTruthConfig()
    imu_cfg.sig_accel_bias_x = 0.0
    imu_cfg.sig_accel_bias_y = 0.0
    imu_cfg.sig_accel_bias_z = 0.0
    imu_cfg.sig_gyro_bias_x = 0.0
    imu_cfg.sig_gyro_bias_y = 0.0
    imu_cfg.sig_gyro_bias_z = 0.0
    imu_cfg.sig_accel_noise = 0.0
    imu_cfg.sig_gyro_noise = 0.0
    imu_cfg.seed = 1234

    runner = m13_py.sim.ClosedLoopRunner(
        sim=sim, nav=nav, guidance=guidance,
        autopilot=autopilot, allocator=allocator,
        imu_config=imu_cfg,
    )
    assert runner.uses_simulated_imu is True
    assert runner.step() is True


# ---------------------------------------------------------------------------
# 2. step() lifecycle
# ---------------------------------------------------------------------------
def test_step_returns_true_and_advances_tick_count():
    sim = build_simulator(duration=1.0)
    _initialize_vertical_launch(sim)
    nav, guidance, autopilot, allocator = _make_passthrough_chain()
    runner = m13_py.sim.ClosedLoopRunner(
        sim=sim, nav=nav, guidance=guidance,
        autopilot=autopilot, allocator=allocator,
    )

    for i in range(5):
        keep = runner.step()
        assert keep is True, f"step #{i} unexpectedly stopped"
    assert runner.tick_count == 5
    # last_tick_us populated after the first step.
    assert runner.last_tick_us > 0.0


# ---------------------------------------------------------------------------
# 3. run() drives the simulator to completion
# ---------------------------------------------------------------------------
def test_run_populates_history_and_terminates():
    sim = build_simulator(duration=0.5, history_min_dt=0.05)
    _initialize_vertical_launch(sim)
    nav, guidance, autopilot, allocator = _make_passthrough_chain()
    runner = m13_py.sim.ClosedLoopRunner(
        sim=sim, nav=nav, guidance=guidance,
        autopilot=autopilot, allocator=allocator,
    )

    runner.run()

    assert runner.tick_count > 0
    assert len(sim.history) > 0
    assert sim.time > 0.0


def test_run_exposes_authoritative_gnc_trace_to_python():
    """The per-tick command trace crosses the pybind boundary intact."""
    sim = build_simulator(duration=0.2, history_min_dt=0.02)
    _initialize_vertical_launch(sim)
    nav, guidance, autopilot, allocator = _make_passthrough_chain()
    runner = m13_py.sim.ClosedLoopRunner(
        sim=sim, nav=nav, guidance=guidance,
        autopilot=autopilot, allocator=allocator,
    )

    runner.run()

    trace = runner.trace
    assert trace, "ClosedLoopRunner.trace must not be dropped by pybind"
    first = trace[0]
    assert first.tick == 0
    assert first.nav_fired is True
    assert first.guidance_fired is True
    assert first.control_fired is True
    assert first.allocation_fired is True
    assert first.allocator_saturation_available is False
    assert first.allocator_saturated is False
    assert first.nav_has_actuator_positions is True
    assert len(first.nav_pos_ned) == 3
    assert len(first.nav_quat) == 4
    assert len(first.actuator_fin_cmd) == 4
    assert len(first.actual_fin_deflections) == 4
    assert math.isfinite(first.tick_us)
    assert first.tick_us > 0.0

    last = trace[-1]
    np.testing.assert_allclose(
        np.asarray(last.actuator_fin_cmd),
        np.asarray(runner.last_actuator_cmd.fin_deflections),
        rtol=0.0,
        atol=0.0,
    )
    assert all(math.isfinite(float(v)) for v in last.control_moment_body)
    assert all(math.isfinite(float(v)) for v in last.forces_body)


def test_trace_exposes_guidance_program_step_to_python():
    """J-GNC-FP (plan §4.2/§4.4) — the guidance-program sequencer step crosses
    pybind into the trace, distinct from the physical flight_phase. A vertical
    launch climbs through a TimeSinceStart guard, so the program must advance
    from segment 0 to segment 1 and the trace must report it."""
    sim = build_simulator(duration=1.0, history_min_dt=0.02)
    _initialize_vertical_launch(sim)
    nav = m13_py.gnc.TruthNavigation()
    program = m13_py.gnc.GuidanceProgramGuidance()
    # seg 0: ballistic until t = 0.1 s mission clock; seg 1: passthrough to
    # end-of-flight. A time guard fires deterministically within the run.
    program.add_segment(
        m13_py.gnc.GuidanceGuard.TimeSinceStart, 0.1,
        m13_py.gnc.BallisticGuidance())
    program.add_segment(
        m13_py.gnc.GuidanceGuard.Manual, float("nan"),
        m13_py.gnc.PassthroughGuidance())
    # PID accepts the ballistic segment's attitude_quaternion command. Using
    # PassthroughAutopilot here is now an intentionally incompatible authored
    # pair under the guidance-law I/O contract.
    autopilot = m13_py.gnc.PIDCascadeAutopilot()
    allocator = m13_py.gnc.BallisticPassthroughAllocator(np.zeros(4))
    runner = m13_py.sim.ClosedLoopRunner(
        sim=sim, nav=nav, guidance=program,
        autopilot=autopilot, allocator=allocator,
    )

    runner.run()
    trace = runner.trace
    assert trace
    # Every sample must flag that an authored program is driving.
    assert all(s.guidance_has_program for s in trace)
    assert all(s.guidance_program_segment_count == 2 for s in trace)
    # The program starts on segment 0 and must advance to segment 1 once the
    # mission clock passes the 0.1 s TimeSinceStart guard.
    assert trace[0].guidance_program_active_index == 0
    assert trace[-1].guidance_program_active_index == 1
    # After the transition the last-fired guard is TimeSinceStart.
    assert (trace[-1].guidance_program_last_transition_guard
            == int(m13_py.gnc.GuidanceGuard.TimeSinceStart))

    # The schema projection preserves the step (and coerces NaN guard values).
    from m13_py.server.schemas import GncGuidanceTraceOut  # noqa: E402
    first_out = GncGuidanceTraceOut.from_sample(trace[0])
    assert first_out.controller_selected_output_domains == [
        "attitude_quaternion"
    ]
    assert first_out.oracle_realization_output_domains == []
    out = GncGuidanceTraceOut.from_sample(trace[-1])
    assert out.has_program is True
    assert out.program_active_index == 1
    assert out.controller_selected_output_domains == []
    assert math.isfinite(out.program_active_guard_value)

    original_oracle = trace[0].guidance_oracle_realization_output_domain_mask
    trace[0].guidance_oracle_realization_output_domain_mask = (1 << 2)
    with pytest.raises(ValueError, match="invalid ideal-oracle realization"):
        GncGuidanceTraceOut.from_sample(trace[0])
    trace[0].guidance_oracle_realization_output_domain_mask = original_oracle

    # The controller-selection wire is composition-aware only on rows where
    # the controller actually executed. A selected alternative must be exactly
    # one emitted member; a multi-rate non-control row deliberately retains the
    # previous selection as a zero-order hold even after a guidance handoff.
    first = trace[0]
    original_selected = first.guidance_controller_selected_output_domain_mask
    first.guidance_controller_selected_output_domain_mask = (1 << 0)
    with pytest.raises(ValueError, match="controller selection inconsistent"):
        GncGuidanceTraceOut.from_sample(first)

    first.guidance_program_output_domains_mask = (1 << 0) | (1 << 1)
    first.guidance_program_reference_output_domain_mask = (1 << 1)
    first.guidance_program_output_composition = 2  # alternatives
    first.guidance_has_accel_cmd = True
    first.guidance_controller_selected_output_domain_mask = (1 << 0) | (1 << 1)
    with pytest.raises(ValueError, match="controller selection inconsistent"):
        GncGuidanceTraceOut.from_sample(first)

    first.guidance_program_output_composition = 3  # compound
    first.guidance_controller_selected_output_domain_mask = (1 << 1)
    with pytest.raises(ValueError, match="controller selection inconsistent"):
        GncGuidanceTraceOut.from_sample(first)

    first.control_fired = False
    first.guidance_controller_selected_output_domain_mask = original_selected
    first.guidance_program_output_domains_mask = (1 << 0)
    first.guidance_program_output_composition = 1  # single
    first.guidance_program_reference_output_domain_mask = (1 << 0)
    # Stale attitude selection vs the newer acceleration contract is correct
    # on a non-control row: the controller command itself is still held.
    assert GncGuidanceTraceOut.from_sample(
        first
    ).controller_selected_output_domains == ["attitude_quaternion"]

    class _PartialAbiProxy:
        def __init__(self, source, hidden):
            self._source = source
            self._hidden = set(hidden)

        def __getattr__(self, name):
            if name in self._hidden:
                raise AttributeError(name)
            return getattr(self._source, name)

    partial = _PartialAbiProxy(
        first, {"guidance_program_output_composition"}
    )
    with pytest.raises(ValueError, match="partially upgraded.*trace ABI"):
        GncGuidanceTraceOut.from_sample(partial)


def test_guidance_output_domain_wire_decoder_is_exhaustive_and_fail_loud():
    """All seven C++ bit positions and four composition ordinals are pinned."""
    from m13_py.server.schemas import (  # noqa: E402
        _decode_guidance_output_composition,
        _decode_guidance_output_domains,
    )

    expected_domains = [
        "acceleration_ned",
        "attitude_quaternion",
        "body_rate",
        "angular_acceleration_body",
        "direct_fin",
        "altitude_setpoint",
        "thrust",
    ]
    for index, expected in enumerate(expected_domains):
        assert _decode_guidance_output_domains(1 << index) == [expected]
    assert _decode_guidance_output_domains((1 << 7) - 1) == expected_domains
    with pytest.raises(ValueError, match="unknown guidance output-domain mask"):
        _decode_guidance_output_domains(1 << 7)

    for ordinal, expected in enumerate(
        ("none", "single", "alternatives", "compound")
    ):
        assert _decode_guidance_output_composition(ordinal) == expected
    with pytest.raises(ValueError, match="unknown guidance output composition"):
        _decode_guidance_output_composition(4)


def test_trace_projects_direct_fin_and_altitude_setpoint_authority_fields():
    """Every canonical guidance authority channel crosses pybind → REST.

    Non-zero values lock the 4-vector ordering and the altitude datum/offset;
    checking only default zeros would not detect a dropped assignment.
    """
    sim = build_simulator(duration=0.1, history_min_dt=0.02)
    _initialize_vertical_launch(sim)
    nav, guidance, autopilot, allocator = _make_passthrough_chain()
    runner = m13_py.sim.ClosedLoopRunner(
        sim=sim, nav=nav, guidance=guidance,
        autopilot=autopilot, allocator=allocator,
    )
    runner.run()
    sample = runner.trace[0]
    sample.guidance_fin_cmd_direct = np.array([0.1, -0.2, 0.3, -0.4])
    sample.guidance_has_fin_cmd_direct = True
    sample.guidance_alt_setpoint_m = 1320.0
    sample.guidance_has_alt_setpoint = True
    sample.guidance_alt_datum_m = 1200.0
    sample.guidance_air_alt_msl_offset_m = 2251.3

    from m13_py.server.schemas import GncGuidanceTraceOut  # noqa: E402
    out = GncGuidanceTraceOut.from_sample(sample)
    assert out.fin_cmd_direct == pytest.approx([0.1, -0.2, 0.3, -0.4])
    assert out.has_fin_cmd_direct is True
    assert out.alt_setpoint_m == pytest.approx(1320.0)
    assert out.has_alt_setpoint is True
    assert out.alt_datum_m == pytest.approx(1200.0)
    assert out.air_alt_msl_offset_m == pytest.approx(2251.3)


def test_trace_projects_fused_runtime_reference_and_control_values_atomically():
    """The REST trace carries values read/applied by FRG, not reconstructed tables."""
    sim = build_simulator(duration=0.1, history_min_dt=0.02)
    _initialize_vertical_launch(sim)
    nav, guidance, autopilot, allocator = _make_passthrough_chain()
    runner = m13_py.sim.ClosedLoopRunner(
        sim=sim, nav=nav, guidance=guidance,
        autopilot=autopilot, allocator=allocator,
    )
    runner.run()
    sample = runner.trace[0]
    sample.guidance_has_frg_reference_tracking = True
    sample.guidance_frg_phase = 2
    sample.guidance_frg_has_attitude_reference = True
    sample.guidance_frg_attitude_lower_index = 7
    sample.guidance_frg_attitude_upper_index = 8
    sample.guidance_frg_attitude_alpha = 0.25
    sample.guidance_frg_pitch_table_rad = 0.7
    sample.guidance_frg_bearing_table_rad = 0.2
    sample.guidance_frg_pitch_trim_rad = 0.03
    sample.guidance_frg_bearing_trim_rad = -0.01
    sample.guidance_frg_pitch_effective_cmd_rad = 0.73
    sample.guidance_frg_bearing_effective_cmd_rad = 0.19
    sample.guidance_frg_pitch_measured_rad = 0.6
    sample.guidance_frg_bearing_measured_rad = 0.1
    sample.guidance_frg_pitch_error_raw_rad = 0.13
    sample.guidance_frg_pitch_error_applied_rad = 0.11
    sample.guidance_frg_bearing_error_rad = 0.09
    sample.guidance_frg_has_lateral_reference = True
    sample.guidance_frg_lateral_lower_index = 3
    sample.guidance_frg_lateral_upper_index = 4
    sample.guidance_frg_lateral_alpha = 0.75
    sample.guidance_frg_lateral_pos_cmd_m = 12.0
    sample.guidance_frg_lateral_vel_cmd_mps = 4.0
    sample.guidance_frg_lateral_pos_measured_m = 9.0
    sample.guidance_frg_lateral_vel_measured_mps = 2.5
    sample.guidance_frg_lateral_pos_error_m = 3.0
    sample.guidance_frg_lateral_vel_error_mps = 1.5
    sample.guidance_frg_lateral_vel_error_weighted_m = 30.0
    sample.guidance_frg_lateral_gain = 0.0012
    sample.guidance_frg_lateral_limit_g = 2.3
    sample.guidance_frg_lateral_accel_cmd_g = 0.0396
    sample.guidance_frg_accel_feedback_pitch_g = 0.4
    sample.guidance_frg_accel_feedback_yaw_g = -0.2
    sample.guidance_frg_terminal_yaw_law = 1
    sample.guidance_frg_terminal_bias_limit_g = 4.0
    sample.guidance_frg_terminal_pitch_limit_g = 5.0
    sample.guidance_frg_terminal_yaw_limit_g = 2.0
    sample.guidance_frg_terminal_pitch_gate_blocked = True
    sample.guidance_frg_terminal_yaw_gate_blocked = False
    sample.guidance_frg_terminal_signed_downrange_m = -125.0
    sample.guidance_frg_terminal_forward_velocity_mps = 315.0
    sample.guidance_frg_launch_gate_held = False
    sample.guidance_frg_pressure_regime = 6
    sample.guidance_frg_pressure_coordinate_semantics = 1
    sample.guidance_frg_rate_axis_convention = 1
    sample.guidance_frg_yaw_command_axis_convention = 1
    sample.guidance_frg_angular_rate_reference = 1
    sample.guidance_frg_roll_attitude_reference = 1
    sample.guidance_frg_control_bank_angle_rad = 0.0125
    sample.guidance_frg_pitch_rate_feedback_mode = 1
    sample.guidance_frg_accel_feedback_output_semantics = 2
    sample.guidance_frg_pitch_control_sign = -1.0
    sample.guidance_frg_yaw_control_sign = 1.0
    sample.guidance_frg_effective_qbar_pa = 55125.0
    sample.guidance_frg_guidance_qbar_pa = 55000.0
    sample.guidance_frg_has_guidance_qbar_sample = True
    sample.guidance_frg_guidance_qbar_sample_boundary = 0
    sample.guidance_frg_boost_peak_latched = True
    sample.guidance_frg_terminal_falling_latched = True
    sample.guidance_frg_control_input_cmd = np.array([0.11, -0.24, 0.0])
    sample.guidance_frg_active_gains = np.array([1.0, 2.0, 3.0, 4.0])
    sample.guidance_frg_virtual_fin_cmd = np.array([0.1, -0.2, 0.3])
    sample.guidance_frg_pitch_command_applied_rad = 0.12
    sample.guidance_frg_pitch_integrand_applied_rad = 0.11
    sample.guidance_frg_pitch_rate_filter_body_z_rad_s = -0.03
    sample.guidance_frg_pitch_rate_feedback_rad_s = -0.02
    sample.guidance_frg_pitch_outer_integrator_rad = 0.01
    sample.guidance_frg_pitch_attitude_term_rad = 0.24
    sample.guidance_frg_pitch_rate_term_rad = -0.06
    sample.guidance_frg_pitch_inner_integrator_term_rad = 0.02
    sample.guidance_frg_pitch_output_pre_rotation_rad = 0.29
    sample.guidance_frg_pitch_equation_sum_rad = 0.29
    sample.guidance_frg_pitch_equation_residual_rad = 0.0
    sample.guidance_frg_pitch_command_limit_rad = 0.30
    sample.guidance_frg_yaw_command_applied_rad = -0.21
    sample.guidance_frg_yaw_integrand_applied_rad = -0.20
    sample.guidance_frg_yaw_rate_filter_body_y_rad_s = 0.031
    sample.guidance_frg_yaw_rate_feedback_rad_s = 0.029
    sample.guidance_frg_yaw_gain_att = 1.7
    sample.guidance_frg_yaw_gain_rate = 0.8
    sample.guidance_frg_yaw_gain_int = 0.3
    sample.guidance_frg_yaw_outer_integrator_rad = -0.01
    sample.guidance_frg_yaw_attitude_term_rad = -0.357
    sample.guidance_frg_yaw_rate_term_rad = 0.0232
    sample.guidance_frg_yaw_inner_integrator_term_rad = 0.004
    sample.guidance_frg_yaw_output_pre_rotation_rad = -0.3942
    sample.guidance_frg_yaw_equation_sum_rad = -0.3942
    sample.guidance_frg_yaw_equation_residual_rad = 0.0
    sample.guidance_frg_yaw_command_limit_rad = 0.25

    from m13_py.server.schemas import GncGuidanceTraceOut  # noqa: E402
    out = GncGuidanceTraceOut.from_sample(sample)
    assert out.frg_reference is not None
    assert out.frg_reference.attitude_lower_index == 7
    assert out.frg_reference.attitude_alpha == pytest.approx(0.25)
    assert out.frg_reference.pitch_effective_cmd_rad == pytest.approx(0.73)
    assert out.frg_reference.lateral_lower_index == 3
    assert out.frg_reference.lateral_pos_error_m == pytest.approx(3.0)
    assert out.frg_reference.lateral_accel_cmd_g == pytest.approx(0.0396)
    assert out.frg_reference.accel_feedback_yaw_g == pytest.approx(-0.2)
    assert out.frg_reference.terminal_yaw_law == 1
    assert out.frg_reference.terminal_bias_limit_g == pytest.approx(4.0)
    assert out.frg_reference.terminal_pitch_limit_g == pytest.approx(5.0)
    assert out.frg_reference.terminal_yaw_limit_g == pytest.approx(2.0)
    assert out.frg_reference.terminal_pitch_gate_blocked is True
    assert out.frg_reference.terminal_yaw_gate_blocked is False
    assert out.frg_reference.terminal_signed_downrange_m == pytest.approx(
        -125.0
    )
    assert out.frg_reference.terminal_forward_velocity_mps == pytest.approx(
        315.0
    )
    assert out.frg_reference.launch_gate_held is False
    assert out.frg_reference.pressure_regime == 6
    assert out.frg_reference.pressure_coordinate_semantics == 1
    assert out.frg_reference.rate_axis_convention == 1
    assert out.frg_reference.yaw_command_axis_convention == 1
    assert out.frg_reference.angular_rate_reference == 1
    assert out.frg_reference.roll_attitude_reference == 1
    assert out.frg_reference.control_bank_angle_rad == pytest.approx(0.0125)
    assert out.frg_reference.pitch_rate_feedback_mode == 1
    assert out.frg_reference.accel_feedback_output_semantics == 2
    assert out.frg_reference.pitch_control_sign == pytest.approx(-1.0)
    assert out.frg_reference.yaw_control_sign == pytest.approx(1.0)
    assert out.frg_reference.effective_qbar_pa == pytest.approx(55125.0)
    assert out.frg_reference.guidance_qbar_pa == pytest.approx(55000.0)
    assert out.frg_reference.has_guidance_qbar_sample is True
    assert out.frg_reference.guidance_qbar_sample_boundary == 0
    assert out.frg_reference.boost_peak_latched is True
    assert out.frg_reference.terminal_falling_latched is True
    assert out.frg_reference.control_input_cmd == pytest.approx(
        [0.11, -0.24, 0.0]
    )
    assert out.frg_reference.active_gains == pytest.approx([1, 2, 3, 4])
    assert out.frg_reference.virtual_fin_cmd == pytest.approx([0.1, -0.2, 0.3])
    assert out.frg_reference.pitch_command_applied_rad == pytest.approx(0.12)
    assert out.frg_reference.pitch_rate_feedback_rad_s == pytest.approx(-0.02)
    assert out.frg_reference.pitch_outer_integrator_rad == pytest.approx(0.01)
    assert out.frg_reference.pitch_attitude_term_rad == pytest.approx(0.24)
    assert out.frg_reference.pitch_rate_term_rad == pytest.approx(-0.06)
    assert out.frg_reference.pitch_output_pre_rotation_rad == pytest.approx(0.29)
    assert out.frg_reference.pitch_equation_residual_rad == pytest.approx(0.0)
    assert out.frg_reference.yaw_command_applied_rad == pytest.approx(-0.21)
    assert out.frg_reference.yaw_integrand_applied_rad == pytest.approx(-0.20)
    assert out.frg_reference.yaw_rate_filter_body_y_rad_s == pytest.approx(
        0.031
    )
    assert out.frg_reference.yaw_rate_feedback_rad_s == pytest.approx(0.029)
    assert out.frg_reference.yaw_gain_att == pytest.approx(1.7)
    assert out.frg_reference.yaw_gain_rate == pytest.approx(0.8)
    assert out.frg_reference.yaw_gain_int == pytest.approx(0.3)
    assert out.frg_reference.yaw_outer_integrator_rad == pytest.approx(-0.01)
    assert out.frg_reference.yaw_attitude_term_rad == pytest.approx(-0.357)
    assert out.frg_reference.yaw_rate_term_rad == pytest.approx(0.0232)
    assert out.frg_reference.yaw_inner_integrator_term_rad == pytest.approx(
        0.004
    )
    assert out.frg_reference.yaw_output_pre_rotation_rad == pytest.approx(
        -0.3942
    )
    assert out.frg_reference.yaw_equation_sum_rad == pytest.approx(-0.3942)
    assert out.frg_reference.yaw_equation_residual_rad == pytest.approx(0.0)
    assert out.frg_reference.yaw_command_limit_rad == pytest.approx(0.25)


def test_runner_stamps_previous_dynamic_pressure_for_every_gnc_backend():
    """q[n-1] is carried beside q[n] without shifting the NavState epoch."""
    sim = build_simulator(duration=0.04, history_min_dt=0.01)
    _initialize_vertical_launch(sim)
    nav, guidance, autopilot, allocator = _make_passthrough_chain()
    runner = m13_py.sim.ClosedLoopRunner(
        sim=sim,
        nav=nav,
        guidance=guidance,
        autopilot=autopilot,
        allocator=allocator,
    )

    runner.run()
    trace = runner.trace
    assert len(trace) >= 2
    assert trace[0].nav_has_previous_q_dynamic_pa is False
    assert trace[0].nav_previous_q_dynamic_pa == 0.0
    assert trace[1].nav_has_previous_q_dynamic_pa is True
    assert trace[1].nav_previous_q_dynamic_pa == pytest.approx(
        trace[0].nav_q_dynamic_pa_used
    )


def test_trace_exposes_navigation_and_controller_diagnostics_to_python():
    """EKF/PID internals cross pybind as fixed trace fields."""
    sim = build_simulator(duration=0.15, history_min_dt=0.02)
    _initialize_vertical_launch(sim)
    nav = m13_py.gnc.EKF15Navigation()
    guidance = m13_py.gnc.BallisticGuidance()
    autopilot = m13_py.gnc.PIDCascadeAutopilot()
    allocator = m13_py.gnc.BallisticPassthroughAllocator(np.zeros(4))
    runner = m13_py.sim.ClosedLoopRunner(
        sim=sim, nav=nav, guidance=guidance,
        autopilot=autopilot, allocator=allocator,
    )

    runner.run()
    trace = runner.trace
    assert trace
    first = trace[0]
    assert first.nav_has_covariance is True
    assert first.nav_covariance_rows == 15
    assert first.nav_covariance_cols == 15
    assert math.isfinite(first.nav_covariance_trace)
    assert first.nav_has_filter_diagnostics is True
    assert math.isfinite(first.nav_innovation_norm)
    assert math.isfinite(first.nav_innovation_chi2)
    assert first.nav_rejections_total >= 0

    # Navigation decision-support diagnostics cross the native boundary as
    # fixed-size data sourced by the estimator itself (never reconstructed in
    # Python).  Use the final retained sample so the non-default GPS/baro/IMU
    # rate gates have actually fired.
    final = trace[-1]
    assert final.nav_has_position_covariance is True
    assert len(final.nav_position_covariance_ned_m2) == 6
    assert all(
        math.isfinite(float(value))
        for value in final.nav_position_covariance_ned_m2
    )
    assert final.nav_gps_supported is True
    assert final.nav_gps_attempts > 0
    assert final.nav_gps_accepted + final.nav_gps_rejected == final.nav_gps_attempts
    assert final.nav_baro_supported is True
    assert final.nav_baro_attempts > 0
    assert final.nav_baro_accepted + final.nav_baro_rejected == final.nav_baro_attempts
    assert final.nav_imu_supported is True
    assert final.nav_imu_samples > 0
    assert final.nav_imu_propagated + final.nav_imu_invalid == final.nav_imu_samples
    assert final.nav_mag_supported is True

    assert first.control_has_pid_integrators is True
    assert len(first.control_omega_integrator) == 3
    assert len(first.control_attitude_integrator) == 3
    assert all(math.isfinite(float(v)) for v in first.control_omega_integrator)
    assert all(
        math.isfinite(float(v)) for v in first.control_attitude_integrator
    )


# ---------------------------------------------------------------------------
# 4. Constructor rejects None backends
# ---------------------------------------------------------------------------
def test_constructor_rejects_none_backends():
    sim = build_simulator(duration=0.1)
    _initialize_vertical_launch(sim)
    nav, guidance, autopilot, allocator = _make_passthrough_chain()

    # pybind11 wraps std::invalid_argument as ValueError; the holder for
    # shared_ptr<NavigationBackend> rejects None as TypeError. Either is
    # acceptable — both surface a "constructor refused" error to the caller.
    with pytest.raises((ValueError, TypeError)):
        m13_py.sim.ClosedLoopRunner(
            sim=sim, nav=None, guidance=guidance,
            autopilot=autopilot, allocator=allocator,
        )

    with pytest.raises((ValueError, TypeError)):
        m13_py.sim.ClosedLoopRunner(
            sim=sim, nav=nav, guidance=None,
            autopilot=autopilot, allocator=allocator,
        )

    with pytest.raises((ValueError, TypeError)):
        m13_py.sim.ClosedLoopRunner(
            sim=sim, nav=nav, guidance=guidance,
            autopilot=None, allocator=allocator,
        )

    with pytest.raises((ValueError, TypeError)):
        m13_py.sim.ClosedLoopRunner(
            sim=sim, nav=nav, guidance=guidance,
            autopilot=autopilot, allocator=None,
        )


# ---------------------------------------------------------------------------
# 5. RateScheduler binding
# ---------------------------------------------------------------------------
def test_rate_scheduler_default_config_at_1ms_dt():
    cfg = m13_py.sim.RateConfig()
    cfg.nav_rate_hz = 100.0
    cfg.guidance_rate_hz = 200.0
    cfg.control_rate_hz = 1000.0
    cfg.allocation_rate_hz = 1000.0

    rs = m13_py.sim.RateScheduler(cfg=cfg, dt=0.001)
    assert rs.nav_stride == 10
    assert rs.guidance_stride == 5
    assert rs.control_stride == 1
    assert rs.allocation_stride == 1

    assert rs.should_tick_nav(0) is True
    assert rs.should_tick_nav(5) is False
    assert rs.should_tick_nav(10) is True

    assert rs.should_tick_guidance(0) is True
    assert rs.should_tick_guidance(5) is True

    # Non-integer divisor rate must be rejected.
    bad = m13_py.sim.RateConfig()
    bad.nav_rate_hz = 333.0
    with pytest.raises(Exception):
        m13_py.sim.RateScheduler(cfg=bad, dt=0.001)


# ---------------------------------------------------------------------------
# 6. py::keep_alive — backends survive after their Python references drop
# ---------------------------------------------------------------------------
def test_keep_alive_pins_backends_after_python_refs_drop():
    """Hand the runner the four backends, drop our Python refs, run a GC
    cycle, then verify ``runner.step()`` still works. The C++ side holds
    the backends alive via ``py::keep_alive`` (SR-CTL-TB-002 lifetime)."""
    sim = build_simulator(duration=0.1)
    _initialize_vertical_launch(sim)

    runner = m13_py.sim.ClosedLoopRunner(
        sim=sim,
        nav=m13_py.gnc.TruthNavigation(),
        guidance=m13_py.gnc.PassthroughGuidance(),
        autopilot=m13_py.gnc.PassthroughAutopilot(),
        allocator=m13_py.gnc.BallisticPassthroughAllocator(np.zeros(4)),
    )
    # No locals reference the backends now — only the runner.
    gc.collect()

    keep = runner.step()
    assert keep is True
    assert runner.tick_count == 1
