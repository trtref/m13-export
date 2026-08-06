"""Rule #41 (F36) + Rule #29 #4 — boost pitch-program handoff is wired.

Proves the launch angle (RunRequest.launch_pitch_deg) CONTINUES into the boost
pitch program instead of the legacy hardcoded 45° (J-R7.RULE41.2):

  * build_guidance_backend("pitch-program", launch_flight_path_angle_deg=γ₀)
    seeds PitchProgramConfig.launch_flight_path_angle_deg — verified behaviourally
    (commanded pitch == γ₀ at zero airspeed).
  * the GravityTurn / Programmed mode selection travels via GuidanceParams.
  * build_chain_for_request threads the launch angle + burn time end-to-end.
  * GuidanceParams accepts the new fields + rejects out-of-envelope values.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

try:
    import m13_py
    _HAVE_M13 = hasattr(m13_py, "gnc") and hasattr(m13_py.gnc, "PitchProgramGuidance")
except Exception:  # pragma: no cover - binding optional in some envs
    _HAVE_M13 = False

pytestmark = pytest.mark.skipif(
    not _HAVE_M13, reason="m13_py.gnc C++ binding unavailable")

if _HAVE_M13:
    from m13_py.server import gnc_factories  # noqa: E402
    from m13_py.server.schemas import GuidanceParams  # noqa: E402


def _commanded_pitch_deg(cmd) -> float:
    """Pitch above horizon (deg) of a body→NED scalar-first quaternion.

    body +X in NED = [.., .., 2(xz - wy)]; pitch = asin(-z).
    """
    w, x, y, z = (float(cmd.quat_cmd[i]) for i in range(4))
    nz = 2.0 * (x * z - w * y)
    return math.degrees(math.asin(max(-1.0, min(1.0, -nz))))


def _commanded_bearing_deg(cmd) -> float:
    """Bearing clockwise from north of commanded body +X."""
    w, x, y, z = (float(cmd.quat_cmd[i]) for i in range(4))
    north = 1.0 - 2.0 * (y * y + z * z)
    east = 2.0 * (x * y + w * z)
    return math.degrees(math.atan2(east, north))


def _nav(t: float, vel) -> "m13_py.gnc.NavState":
    n = m13_py.gnc.NavState()
    n.t = t
    n.vel_ned = np.asarray(vel, dtype=float)
    return n


# ---------------------------------------------------------------------------
# 1. The Rule #41 handoff: launch angle seeds γ₀ (not a hardcoded 45°).
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("gamma0", [25.0, 60.0, 88.0])
def test_factory_seeds_launch_flight_path_angle(gamma0):
    g = gnc_factories.build_guidance_backend(
        "pitch-program", launch_flight_path_angle_deg=gamma0)
    assert isinstance(g, m13_py.gnc.PitchProgramGuidance)
    assert g.mode == m13_py.gnc.PitchProgramMode.GravityTurn
    # Zero velocity (< airspeed gate) → the law holds γ₀ (the launch-angle seed).
    cmd = g.compute(_nav(0.0, [0.0, 0.0, 0.0]), None, 4)
    assert cmd.has_quat_cmd
    assert _commanded_pitch_deg(cmd) == pytest.approx(gamma0, abs=1e-4)


def test_factory_defaults_to_45_when_no_launch_angle_supplied():
    # No launch angle threaded → C++ default γ₀ = 90 (vertical), NOT the old 45.
    g = gnc_factories.build_guidance_backend("pitch-program")
    cmd = g.compute(_nav(0.0, [0.0, 0.0, 0.0]), None, 4)
    assert _commanded_pitch_deg(cmd) == pytest.approx(90.0, abs=1e-4)


# ---------------------------------------------------------------------------
# 2. Mode selection travels via GuidanceParams.
# ---------------------------------------------------------------------------
def test_programmed_mode_selected_via_params():
    params = GuidanceParams(pitch_program_mode="programmed",
                            pitch_program_burnout_pitch_deg=30.0)
    g = gnc_factories.build_guidance_backend(
        "pitch-program", params=params,
        launch_flight_path_angle_deg=80.0, boost_burn_time_s=10.0)
    assert g.mode == m13_py.gnc.PitchProgramMode.Programmed
    # At boost start the programmed schedule begins at γ₀ = 80°.
    cmd = g.compute(_nav(0.0, [0.0, 0.0, 0.0]), None, 4)
    assert _commanded_pitch_deg(cmd) == pytest.approx(80.0, abs=1e-4)


def test_default_mode_is_gravity_turn():
    g = gnc_factories.build_guidance_backend(
        "pitch-program", launch_flight_path_angle_deg=70.0)
    assert g.mode == m13_py.gnc.PitchProgramMode.GravityTurn


# ---------------------------------------------------------------------------
# 3. build_chain_for_request threads the launch angle + burn time.
# ---------------------------------------------------------------------------
def test_build_chain_threads_launch_angle_into_pitch_program():
    _, guidance, _, _ = gnc_factories.build_chain_for_request(
        "truth", "pitch-program", "passthrough", "fins",
        launch_flight_path_angle_deg=33.0, boost_burn_time_s=5.0)
    assert isinstance(guidance, m13_py.gnc.PitchProgramGuidance)
    cmd = guidance.compute(_nav(0.0, [0.0, 0.0, 0.0]), None, 4)
    assert _commanded_pitch_deg(cmd) == pytest.approx(33.0, abs=1e-4)


# ---------------------------------------------------------------------------
# 4. Schema (Rule #14 + #32): accepts the new fields, rejects out-of-envelope.
# ---------------------------------------------------------------------------
def test_guidance_params_accepts_pitch_program_fields():
    p = GuidanceParams(pitch_program_mode="programmed",
                       pitch_program_burnout_pitch_deg=-30.0)
    assert p.pitch_program_mode == "programmed"
    assert p.pitch_program_burnout_pitch_deg == -30.0


def test_guidance_params_rejects_out_of_envelope_burnout_pitch():
    with pytest.raises(Exception):
        GuidanceParams(pitch_program_burnout_pitch_deg=120.0)
    with pytest.raises(Exception):
        GuidanceParams(pitch_program_mode="nonsense")


# ---------------------------------------------------------------------------
# 5. A1 — Rule #37: the programmed-mode burnout pitch DEFAULT is DERIVED from
#    the rocket's thrust-accel + burn time (gravity-turn ODE), not a flat 45°.
# ---------------------------------------------------------------------------
def _burnout_pitch_of(g, gamma0, burn_time) -> float:
    """Read the commanded pitch at burnout (t = burn_time) from a programmed law."""
    g.compute(_nav(0.0, [0.0, 0.0, 0.0]), None, 4)  # records boost start at t=0
    cmd = g.compute(_nav(burn_time, [0.0, 0.0, 0.0]), None, 4)
    return _commanded_pitch_deg(cmd)


def test_derived_burnout_default_differs_from_flat_45():
    params = GuidanceParams(pitch_program_mode="programmed")  # no burnout override
    # Weak rocket (low thrust-accel) over a 10 s burn from a near-vertical launch
    # → the gravity turn bleeds a lot of pitch → burnout well below both 85 and 45.
    g = gnc_factories.build_guidance_backend(
        "pitch-program", params=params,
        launch_flight_path_angle_deg=85.0,
        boost_burn_time_s=10.0, boost_thrust_accel_mps2=20.0)
    bo = _burnout_pitch_of(g, 85.0, 10.0)
    assert bo < 85.0, "gravity-turn burnout must be below the launch angle"
    assert abs(bo - 45.0) > 1.0, "derived default must NOT be the flat 45° C++ default"


def test_higher_thrust_accel_keeps_pitch_higher():
    # Rule #37 sanity: a higher T/W turns over LESS over the same burn → higher
    # burnout pitch (the value genuinely tracks the rocket).
    p = GuidanceParams(pitch_program_mode="programmed")
    g_lo = gnc_factories.build_guidance_backend(
        "pitch-program", params=p, launch_flight_path_angle_deg=85.0,
        boost_burn_time_s=10.0, boost_thrust_accel_mps2=20.0)
    g_hi = gnc_factories.build_guidance_backend(
        "pitch-program", params=p, launch_flight_path_angle_deg=85.0,
        boost_burn_time_s=10.0, boost_thrust_accel_mps2=120.0)
    assert _burnout_pitch_of(g_hi, 85.0, 10.0) > _burnout_pitch_of(g_lo, 85.0, 10.0)


def test_operator_override_wins_over_derived_default():
    params = GuidanceParams(pitch_program_mode="programmed",
                            pitch_program_burnout_pitch_deg=30.0)
    g = gnc_factories.build_guidance_backend(
        "pitch-program", params=params, launch_flight_path_angle_deg=85.0,
        boost_burn_time_s=10.0, boost_thrust_accel_mps2=20.0)
    assert _burnout_pitch_of(g, 85.0, 10.0) == pytest.approx(30.0, abs=1e-3)


def test_no_thrust_accel_keeps_cpp_default_45():
    # Honest fallback (Rule #13): no rocket data → C++ default 45°, not fabricated.
    params = GuidanceParams(pitch_program_mode="programmed")
    g = gnc_factories.build_guidance_backend(
        "pitch-program", params=params, launch_flight_path_angle_deg=85.0,
        boost_burn_time_s=10.0, boost_thrust_accel_mps2=None)
    assert _burnout_pitch_of(g, 85.0, 10.0) == pytest.approx(45.0, abs=1e-3)


# ---------------------------------------------------------------------------
# 6. J-GNC-PITCHTAB — the Tabulated θ(t) schedule REACHES the runtime and the
#    commanded pitch FOLLOWS it: piecewise-linear between knots, clamp-hold
#    outside the schedule window. This is the runtime-reach proof (Rule #16 /
#    #99) for the operator-authored multi-point program — the same factory the
#    /api/runs pipeline uses forwards the schedule into the C++ PitchProgram.
# ---------------------------------------------------------------------------
def _tabulated_law(
    sched_s,
    sched_deg,
    *,
    sched_bearing_deg=None,
    gamma0=85.0,
):
    params = GuidanceParams(
        pitch_program_mode="tabulated",
        pitch_program_schedule_s=list(sched_s),
        pitch_program_schedule_deg=list(sched_deg),
        pitch_program_bearing_schedule_deg=(
            list(sched_bearing_deg)
            if sched_bearing_deg is not None
            else None
        ),
    )
    g = gnc_factories.build_guidance_backend(
        "pitch-program", params=params, launch_flight_path_angle_deg=gamma0)
    assert g.mode == m13_py.gnc.PitchProgramMode.Tabulated
    # Record the boost start (t=0) so schedule time is relative to boost start.
    g.compute(_nav(0.0, [0.0, 0.0, 0.0]), None, 4)
    return g


def _cmd_pitch_at(g, t: float) -> float:
    # Zero airspeed keeps the law in its open-loop θ(t) branch (no velocity
    # alignment), so the commanded pitch is exactly the schedule lookup.
    cmd = g.compute(_nav(t, [0.0, 0.0, 0.0]), None, 4)
    assert cmd.has_quat_cmd
    return _commanded_pitch_deg(cmd)


def test_tabulated_schedule_commands_pitch_at_each_knot():
    sched_s = [0.0, 4.0, 8.0, 12.0]
    sched_deg = [85.0, 70.0, 52.0, 40.0]
    g = _tabulated_law(sched_s, sched_deg)
    for t, theta in zip(sched_s, sched_deg):
        assert _cmd_pitch_at(g, t) == pytest.approx(theta, abs=1e-3), (
            f"tabulated schedule must command {theta}° at t={t}s")


def test_tabulated_schedule_interpolates_linearly_between_knots():
    # Midpoint of the [0s,85°]→[4s,65°] segment must land at 75° (piecewise
    # linear), NOT snap to a knot value.
    g = _tabulated_law([0.0, 4.0, 8.0], [85.0, 65.0, 45.0])
    assert _cmd_pitch_at(g, 2.0) == pytest.approx(75.0, abs=1e-3)
    assert _cmd_pitch_at(g, 6.0) == pytest.approx(55.0, abs=1e-3)


def test_tabulated_time_axis_changes_commanded_pitch():
    """Rule #99: changing only pitch_program_schedule_s changes θ at the same t."""
    early = _tabulated_law([0.0, 2.0, 8.0], [85.0, 65.0, 45.0])
    late = _tabulated_law([0.0, 4.0, 8.0], [85.0, 65.0, 45.0])
    assert _cmd_pitch_at(early, 2.0) == pytest.approx(65.0, abs=1e-3)
    assert _cmd_pitch_at(late, 2.0) == pytest.approx(75.0, abs=1e-3)


def test_tabulated_bearing_schedule_changes_commanded_bearing():
    """Rule #99: psic knots steer the commanded body bearing, not just storage."""
    north = _tabulated_law(
        [0.0, 10.0],
        [60.0, 60.0],
        sched_bearing_deg=[0.0, 0.0],
    )
    east = _tabulated_law(
        [0.0, 10.0],
        [60.0, 60.0],
        sched_bearing_deg=[90.0, 90.0],
    )
    north_cmd = north.compute(_nav(5.0, [0.0, 0.0, 0.0]), None, 4)
    east_cmd = east.compute(_nav(5.0, [0.0, 0.0, 0.0]), None, 4)
    assert _commanded_bearing_deg(north_cmd) == pytest.approx(0.0, abs=1e-3)
    assert _commanded_bearing_deg(east_cmd) == pytest.approx(90.0, abs=1e-3)


def test_tabulated_schedule_clamp_holds_outside_window():
    # Before the first knot holds the first value; after the last knot holds
    # the last value (clamp-hold, Rule #13 fail-closed continuity).
    g = _tabulated_law([2.0, 6.0], [80.0, 50.0])
    assert _cmd_pitch_at(g, 0.0) == pytest.approx(80.0, abs=1e-3), "pre-window hold"
    assert _cmd_pitch_at(g, 1.9) == pytest.approx(80.0, abs=1e-3)
    assert _cmd_pitch_at(g, 6.0) == pytest.approx(50.0, abs=1e-3)
    assert _cmd_pitch_at(g, 99.0) == pytest.approx(50.0, abs=1e-3), "post-window hold"


def test_tabulated_under_two_points_fails_closed_to_gamma0_hold():
    # A single-point schedule cannot interpolate → the law fails closed to a
    # γ₀ hold (Rule #13) instead of steering off a degenerate table.
    g = _tabulated_law([0.0], [30.0], gamma0=72.0)
    assert _cmd_pitch_at(g, 0.0) == pytest.approx(72.0, abs=1e-3)
    assert _cmd_pitch_at(g, 5.0) == pytest.approx(72.0, abs=1e-3)
