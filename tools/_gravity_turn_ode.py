#!/usr/bin/env python3
"""_gravity_turn_ode.py — shared flat-Earth gravity-turn ODE (Rule #23).

Single source of truth for the point-mass gravity-turn integrator, consumed by:

  - ``tools/generate_pitch_program_baseline.py`` — the FROZEN Rule #19 baseline
    CSV that ``core_cpp/tests/test_pitch_program_baseline.cpp`` re-integrates and
    matches.
  - ``tools/design_pitch_schedule.py`` — the design-only θ(t) schedule shaper
    (SR-GUI-PITCHPROG-003).

Physics (Zarchan, "Tactical and Strategic Missile Guidance", 6th ed., Ch.12
"Gravity Turn"): the thrust vector is aligned with the velocity vector (zero
angle of attack), so the flight-path angle ``gamma`` starts at ``gamma0`` and is
turned DOWN by gravity:

    dV/dt     = aT - g*sin(gamma)        # along velocity
    dgamma/dt = -(g/V)*cos(gamma)        # gravity bends the path down
    dx/dt     = V*cos(gamma)             # downrange
    dh/dt     = V*sin(gamma)             # altitude

Deterministic (Rule #20): pure RK4, fixed step, no RNG / wall clock.
Design-only (Rule #6): pure math helper, never linked into flight code.

The functions are parametric in ``a_thrust`` / ``g0`` so the frozen baseline
(``a_thrust = 40.0``, ``g0 = 9.80665``) and the schedule designer (operator
targets) share ONE integrator without copying float operations — reproducing the
baseline CSV bit-for-bit (verified by ``generate_pitch_program_baseline.py``'s
byte-identical output).
"""

from __future__ import annotations

import math

# Standard gravity (m/s^2). Matches the C++ core kStandardGravity.
G0 = 9.80665

State = tuple[float, float, float, float]  # (v_mps, gamma_rad, x_m, h_m)


def deriv(state: State, a_thrust: float, g0: float = G0) -> State:
    """Gravity-turn state derivative. ``a_thrust`` = along-velocity accel."""
    v, gamma, _x, _h = state
    v = max(v, 1e-6)  # guard the 1/V term (V stays positive under thrust)
    dv = a_thrust - g0 * math.sin(gamma)
    dgamma = -(g0 / v) * math.cos(gamma)
    dx = v * math.cos(gamma)
    dh = v * math.sin(gamma)
    return dv, dgamma, dx, dh


def rk4_step(s: State, dt: float, a_thrust: float, g0: float = G0) -> State:
    """One fixed-step RK4 integration step of the gravity-turn ODE."""
    k1 = deriv(s, a_thrust, g0)
    s2 = tuple(s[i] + 0.5 * dt * k1[i] for i in range(4))
    k2 = deriv(s2, a_thrust, g0)
    s3 = tuple(s[i] + 0.5 * dt * k2[i] for i in range(4))
    k3 = deriv(s3, a_thrust, g0)
    s4 = tuple(s[i] + dt * k3[i] for i in range(4))
    k4 = deriv(s4, a_thrust, g0)
    return tuple(s[i] + (dt / 6.0) * (k1[i] + 2 * k2[i] + 2 * k3[i] + k4[i])
                 for i in range(4))


def integrate(
    gamma0_rad: float,
    v0: float,
    dt: float,
    t_end: float,
    a_thrust: float,
    g0: float = G0,
) -> list[tuple[float, float, float, float]]:
    """Integrate the gravity-turn ODE from ``(v0, gamma0)`` at ``t = 0``.

    Returns the FULL per-step trajectory ``[(t_s, v_mps, gamma_rad, x_m, h_m)]``
    (one row per RK4 step, plus the ``t = 0`` initial row). Callers sample as
    needed — the baseline generator emits every ``SAMPLE_EVERY`` rows; the
    designer picks ``n_knots`` evenly-spaced rows.
    """
    s: State = (v0, gamma0_rad, 0.0, 0.0)
    traj: list[tuple[float, float, float, float]] = [(0.0, *s)]
    n = int(round(t_end / dt))
    for i in range(1, n + 1):
        s = rk4_step(s, dt, a_thrust, g0)
        traj.append((i * dt, *s))
    return traj
