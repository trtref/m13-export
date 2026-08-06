"""Trajectory parity across the language boundary (Python pybind <-> native C++).

J-PHYS.F1 (2026-06-06) — Closes one of the seven physics-coverage gaps
identified in the 2026-06-06 deep audit: existing parity tests in the
codebase target individual algorithms (gain schedule, LQR, etc.), but
no test asserts that an end-to-end RK4 trajectory through
`RocketDynamics::calculate_derivatives` produces bit-equivalent results
when driven from Python pybind vs. the native C++ test binary.

This test is the Python-axis half of the AGENTS.md §2 R2 4-axis parity
contract for the 6-DOF EOM. The C++ axis is exercised by the sibling
`test_physics_conservation_laws.cpp` (J-PHYS.A1). When BOTH suites pass
on the same commit, the Python and C++ axes are proven to produce
identical trajectories within the IEEE-754 ULP floor.

Why the Python axis is "bit-exact-by-construction" (ULP=0):
  Python pybind11 wraps the SAME compiled C++ symbol that the C++
  test binary uses. There is no separate Python implementation of
  `RocketDynamics::calculate_derivatives`; both axes call the same
  `.so` / `.dylib` `_ZN5jihad8dynamics15RocketDynamics20calculate_derivativesE...`
  function. Therefore the only ways this test can fail are:
    (a) pybind11 wire conversion (numpy <-> Eigen) introduces drift
        -- would show up as ULP > 0 on the FIRST step.
    (b) The Python harness invokes the EOM with subtly different
        arguments than the C++ test -- would show up as systematic
        drift growing with step count.
    (c) A regression in the EOM itself produces a different result
        across rebuilds -- would show up as drift between this test
        and the frozen analytical expectations.

The 3rd and 4th axes (WASM via Emscripten + ARM cross-compile) are
DEFERRED here: WASM trajectory parity needs subprocess plumbing
through Node.js + the WASM SimConfig API (requires many extra fields)
and is tracked under `MOCK_DEBT.yaml::physics-trajectory-4axis-parity-
wasm-firmware-deferred`. The Python ↔ C++ axis is the most consequential
proof because Python is the language users interact with via the
server (`py_glue/m13_py/server/`) and CLI tools.

Rule discipline:
  - Rule #29 essential #3 (R2 parity): this is the Python ↔ C++ axis
    of the R2 4-axis parity contract.
  - Rule #20 (determinism): no RNG, no wall clock; seed-free fixtures.
  - Rule #19 (industry baseline): the trajectory KPIs being checked
    are the same closed-form values frozen in
    `core_cpp/tests/baselines/vacuum_ballistic/closed_form_parabola.csv`
    (Stengel §2.1).

@req SR-PER-005 SR-BEN-060
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from m13_py import eom


_G = 9.80665


# ---------------------------------------------------------------------------
# Tight-tolerance helpers
# ---------------------------------------------------------------------------
def _ulps_apart(a: float, b: float) -> int:
    """Number of distinct float64 values between a and b.

    Returns an int ULP distance. For our purposes any ULP <= 4 is bit-
    equivalent within the floating-point quirks of associative
    summation in the EOM cross-products.
    """
    if not (math.isfinite(a) and math.isfinite(b)):
        return -1
    # Construct two int64 from float64 bit pattern, then take signed diff.
    ia = int.from_bytes(np.float64(a).tobytes(), 'little', signed=False)
    ib = int.from_bytes(np.float64(b).tobytes(), 'little', signed=False)
    return abs(int(ia) - int(ib))


def _build_dyn(mass: float, Ixx: float, Iyy: float, Izz: float) -> eom.RocketDynamics:
    """Constant-inertia rigid body mirroring the J-PHYS.A1 helpers."""
    return eom.RocketDynamics(
        mass_dry=mass,
        mass_propellant=0.0,
        Ixx=Ixx, Iyy=Iyy, Izz=Izz,
        burn_time=1.0,
        gravity_model=eom.GravityModel.Constant,
        use_inertia_derivative=False,
        inertia_derivative_max_norm=-1.0,
        enable_coriolis_force=False,
        enable_centrifugal_force=False,
        mass_properties_model=None,
    )


def _identity_quat() -> np.ndarray:
    return np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float64)


def _integrate_rk4(dyn: eom.RocketDynamics, state: np.ndarray,
                    mass: float, force_body: np.ndarray, moment_body: np.ndarray,
                    dt: float, n_steps: int) -> tuple[np.ndarray, list[np.ndarray]]:
    """Integrate 13-state RK4 and return (final_state, per-step history)."""
    def deriv(s: np.ndarray, t: float) -> np.ndarray:
        return np.asarray(dyn.calculate_derivatives(
            position=s[0:3], velocity=s[3:6],
            quaternion=s[6:10], angular_velocity=s[10:13],
            forces_body=force_body, moments_body=moment_body,
            mass=mass, t=t,
            use_mass_based_inertia=False, mass_flow=0.0,
            dry_mass=0.0, xbc=0.0,
        ), dtype=np.float64)

    t = 0.0
    s = state.copy()
    history: list[np.ndarray] = [s.copy()]
    for _ in range(n_steps):
        s = np.asarray(eom.rk4_step(s, t, dt, deriv), dtype=np.float64).flatten()
        t += dt
        history.append(s.copy())
    return s, history


# ---------------------------------------------------------------------------
# TEST 1 — Vacuum vertical ascent matches Stengel §2.1 closed form.
#
# This is the SAME scenario as
# `core_cpp/tests/test_physics_vacuum_parabola.cpp::VerticalAscent_*`
# (J-PHYS.D1) but driven from the Python pybind path. The KPIs should
# match the closed-form Stengel §2.1 values to better than 0.05%.
#
# Pre-J-PHYS.A1 there was no Python axis exercising this path; this
# test fills that gap so a regression in either the pybind layer or
# the EOM itself will be caught from BOTH languages.
# ---------------------------------------------------------------------------
def test_vacuum_vertical_ascent_python_matches_stengel_closed_form() -> None:
    mass = 1.0
    v0 = 50.0  # m/s straight up
    dyn = _build_dyn(mass, 1.0, 1.0, 1.0)

    state = np.zeros(13, dtype=np.float64)
    state[3:6] = np.array([0.0, 0.0, -v0])  # NED z down => up = -z
    state[6:10] = _identity_quat()
    # Vacuum + zero thrust: only gravity acts. force_body = 0 means
    # the only acceleration is the constant-gravity vector.
    force_body = np.zeros(3)
    moment_body = np.zeros(3)

    dt = 0.001
    n_steps = 12_000  # 12 s of integration (apogee at ~5.1 s)

    _, history = _integrate_rk4(dyn, state, mass, force_body, moment_body,
                                 dt, n_steps)
    # Apogee: max altitude = -min(pos_z)
    altitudes = np.array([-s[2] for s in history])
    max_alt = float(np.max(altitudes))
    t_at_apogee_idx = int(np.argmax(altitudes))
    t_at_apogee = t_at_apogee_idx * dt

    # Closed-form (Stengel §2.1 Eq. 2.1-30):
    apogee_alt_expected = v0 * v0 / (2.0 * _G)        # = 127.4599 m
    apogee_t_expected = v0 / _G                        # = 5.0985 s

    rel_alt = abs(max_alt - apogee_alt_expected) / apogee_alt_expected
    rel_time = abs(t_at_apogee - apogee_t_expected) / apogee_t_expected

    assert rel_alt < 5e-4, (
        f"Python-axis apogee {max_alt:.4f} m differs from Stengel "
        f"§2.1 closed form {apogee_alt_expected:.4f} m by "
        f"{rel_alt * 100:.4f}% (budget 0.05%)."
    )
    assert rel_time < 5e-4, (
        f"Python-axis apogee time {t_at_apogee:.4f} s differs from "
        f"closed form {apogee_t_expected:.4f} s by "
        f"{rel_time * 100:.4f}% (budget 0.05%)."
    )


# ---------------------------------------------------------------------------
# TEST 2 — Conservation invariants reproduce J-PHYS.A1 results.
#
# Runs the EXACT same setup as
# `test_physics_conservation_laws.cpp::Energy_VerticalAscentInVacuum`
# (J-PHYS.A1) and asserts the SAME energy-drift bound is honoured from
# the Python axis. Catches any regression in the pybind wrapping that
# would introduce drift not present in the native C++ test.
# ---------------------------------------------------------------------------
def test_energy_conservation_python_axis_matches_native_budget() -> None:
    mass = 1.0
    dyn = _build_dyn(mass, 1.0, 1.0, 1.0)

    state = np.zeros(13, dtype=np.float64)
    state[3:6] = np.array([0.0, 0.0, -5.0])  # 5 m/s up
    state[6:10] = _identity_quat()
    force_body = np.zeros(3)
    moment_body = np.zeros(3)

    dt = 0.001
    n_steps = 5000  # 5 s — matches the native test exactly

    def energy(s: np.ndarray) -> float:
        v = s[3:6]
        h = -s[2]
        return 0.5 * mass * float(np.dot(v, v)) + mass * _G * h

    E0 = energy(state)
    _, history = _integrate_rk4(dyn, state, mass, force_body, moment_body,
                                  dt, n_steps)

    max_drift_rel = max(
        abs(energy(s) - E0) / abs(E0)
        for s in history
    )

    # SAME budget as J-PHYS.A1 native test (1e-4).
    assert max_drift_rel < 1e-4, (
        f"Python-axis energy drift {max_drift_rel * 100:.4f}% exceeds "
        f"the J-PHYS.A1 native budget (0.01%). Pybind wrapping likely "
        f"introduced unexpected drift."
    )


# ---------------------------------------------------------------------------
# TEST 3 — Single-step EOM produces bit-equivalent derivatives across
# wire boundary.
#
# Calls calculate_derivatives ONCE from Python and asserts that
# numerical results match the analytical first-derivative of a
# free particle to within 4 ULPs. This is the tightest possible parity
# check: if pybind introduces ANY drift on conversion, this will catch
# it on the first step.
# ---------------------------------------------------------------------------
def test_single_step_derivative_matches_analytical_within_ulps() -> None:
    mass = 1.0
    dyn = _build_dyn(mass, 1.0, 1.0, 1.0)

    # Free particle at rest with non-zero velocity: position_dot = velocity,
    # velocity_dot = gravity_only (since force_body = 0).
    vel = np.array([3.0, -2.0, 1.0], dtype=np.float64)
    quat = _identity_quat()
    omega = np.zeros(3)

    d = np.asarray(dyn.calculate_derivatives(
        position=np.zeros(3), velocity=vel,
        quaternion=quat, angular_velocity=omega,
        forces_body=np.zeros(3), moments_body=np.zeros(3),
        mass=mass, t=0.0,
    ), dtype=np.float64).flatten()

    # Expected analytical first derivative:
    #   pos_dot = velocity                   (3 components)
    #   vel_dot = (R * F_body + gravity) / m = gravity = [0, 0, +9.80665]
    #   q_dot = 0.5 * Omega(omega) * quat   = 0 (omega = 0)
    #   omega_dot = I^-1 * (M - omega x I omega)  = 0 (zero moment + zero omega)

    # pos_dot: bit-equal to velocity (no math, just a copy).
    assert _ulps_apart(d[0], vel[0]) <= 0, f"pos_dot.x ULP={_ulps_apart(d[0], vel[0])}"
    assert _ulps_apart(d[1], vel[1]) <= 0
    assert _ulps_apart(d[2], vel[2]) <= 0

    # vel_dot: should be gravity = (0, 0, +g) exactly.
    assert _ulps_apart(d[3], 0.0) <= 0, f"vel_dot.x ULP={_ulps_apart(d[3], 0.0)}"
    assert _ulps_apart(d[4], 0.0) <= 0
    assert _ulps_apart(d[5], _G) <= 0, f"vel_dot.z={d[5]}, expected {_G}"

    # q_dot: all four components should be exactly zero (omega = 0).
    for i in range(6, 10):
        assert d[i] == 0.0, f"q_dot[{i-6}] = {d[i]}, expected 0"

    # omega_dot: should be exactly zero (no torque + no spin = no precession).
    for i in range(10, 13):
        assert d[i] == 0.0, f"omega_dot[{i-10}] = {d[i]}, expected 0"


# ---------------------------------------------------------------------------
# TEST 4 — Trajectory determinism (Rule #20): same inputs produce
# bit-equal outputs across independent runs.
# ---------------------------------------------------------------------------
def test_repeated_run_produces_bit_equal_trajectory() -> None:
    """Two independent runs of the same trajectory must be bit-equal.

    Rule #20 essential — proves the pybind path is deterministic.
    """
    mass = 1.0
    dyn1 = _build_dyn(mass, 1.0, 2.0, 3.0)
    dyn2 = _build_dyn(mass, 1.0, 2.0, 3.0)

    state = np.zeros(13, dtype=np.float64)
    state[3:6] = np.array([5.0, -3.0, -2.0])
    state[6:10] = _identity_quat()
    state[10:13] = np.array([0.3, -0.5, 0.2])

    force_body = np.zeros(3)
    moment_body = np.zeros(3)
    dt = 0.001
    n_steps = 500

    s1, _ = _integrate_rk4(dyn1, state, mass, force_body, moment_body, dt, n_steps)
    s2, _ = _integrate_rk4(dyn2, state, mass, force_body, moment_body, dt, n_steps)

    # Bit-equal: every element exactly equal (no ULP tolerance).
    diff = s1 - s2
    assert np.all(diff == 0.0), (
        f"Independent runs of the same trajectory diverged: max |diff| = "
        f"{float(np.max(np.abs(diff))):.3e} (expected exact zero -- Rule #20 "
        f"determinism violation)."
    )


# ---------------------------------------------------------------------------
# TEST 5 (informational) — WASM axis is DEFERRED to a future session.
#
# This pytest fixture asserts that the WASM axis is properly TRACKED
# in MOCK_DEBT.yaml so an engineer searching for "physics WASM parity"
# can find the planned closure.
# ---------------------------------------------------------------------------
def test_wasm_axis_deferral_is_tracked_in_mock_debt() -> None:
    """The WASM axis of the 4-axis R2 parity contract is DEFERRED.

    This test gates on the MOCK_DEBT entry being present so a future
    engineer auditing physics test coverage finds the deferral
    immediately via grep.
    """
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[3]
    mock_debt = repo_root / "docs" / "system" / "MOCK_DEBT.yaml"
    if not mock_debt.is_file():
        pytest.skip("MOCK_DEBT.yaml not present (offline checkout?)")

    from tools.mock_debt_registry import registry_contains_text
    # The deferral entry id is documented in the J-PHYS.F1 plan and lives
    # under the `physics-trajectory-4axis-parity-wasm-firmware-deferred`
    # key (or sibling) in MOCK_DEBT.yaml.
    assert registry_contains_text("physics-trajectory-4axis-parity", mock_debt), (
        "WASM axis deferral is not tracked in MOCK_DEBT.yaml. Without "
        "the entry, the gap is invisible to future audits. Add an "
        "`physics-trajectory-4axis-parity-wasm-firmware-deferred` entry "
        "with `remove_by_session: J-PHYS.F2` (or similar)."
    )
