#!/usr/bin/env python3
"""generate_pitch_program_baseline.py — Rule #19 baseline for PitchProgramGuidance.

Integrates the flat-Earth gravity-turn point-mass ODE (Zarchan, "Tactical and
Strategic Missile Guidance", 6th ed., Ch.12 "Gravity Turn"): the thrust vector
is aligned with the velocity vector (zero angle of attack), so the flight-path
angle gamma starts at the launch value gamma0 and is turned DOWN by gravity:

    dV/dt     = aT - g*sin(gamma)        # along velocity
    dgamma/dt = -(g/V)*cos(gamma)        # gravity bends the path down
    dx/dt     = V*cos(gamma)             # downrange
    dh/dt     = V*sin(gamma)             # altitude

This is the closed-form definition Zarchan Ch.12 gives ("If we attempt to align
the thrust vector with the booster velocity vector, we will obtain a gravity
turn") + the qualitative result Fig. 12.11 reports (gamma decreases from gamma0;
a shallow gamma0 crashes the booster into the Earth).

The emitted CSV is the FROZEN reference trajectory consumed by
core_cpp/tests/test_pitch_program_baseline.cpp, which (a) re-integrates the same
ODE and matches it (locks the reference physics), and (b) drives
PitchProgramGuidance in GravityTurn mode with the per-row velocity and asserts
the commanded body +X aligns with the velocity (the gravity-turn condition).

Deterministic (Rule #20): pure RK4, fixed step, no RNG / wall clock.

The gravity-turn integrator itself lives in the shared ``tools/_gravity_turn_ode``
helper (Rule #23) — the SAME integrator the design-only schedule shaper
(``tools/design_pitch_schedule.py``, SR-GUI-PITCHPROG-003) consumes. This module
supplies the FROZEN constants + the every-``SAMPLE_EVERY`` sampling that produces
the checked-in reference CSV bit-for-bit.

Usage:  python3 tools/generate_pitch_program_baseline.py --write
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _gravity_turn_ode import integrate  # noqa: E402  (shared ODE, Rule #23)

G0 = 9.80665           # m/s^2 (standard gravity)
A_THRUST = 40.0        # m/s^2 thrust accel (~4 g — Zarchan: "about 4 g at the beginning")
GAMMA0_DEG = 85.0      # launch flight-path angle (Listing 12.2 default)
V0 = 30.0              # m/s post-rail speed (> 0 to avoid the dgamma/dt singularity)
DT = 0.05              # s integration step
T_END = 20.0           # s
SAMPLE_EVERY = 40      # emit every 40 steps (2.0 s)

OUT = Path("core_cpp/tests/baselines/pitch_program/gravity_turn_ascent.csv")


def integrate_sampled() -> list[tuple[float, float, float, float]]:
    """Full-trajectory gravity-turn integration, sampled every SAMPLE_EVERY
    steps (2.0 s). Delegates the physics to the shared ODE helper so the
    designer and the baseline stay one integrator (Rule #23)."""
    full = integrate(math.radians(GAMMA0_DEG), V0, DT, T_END, A_THRUST, G0)
    # full[i] corresponds to RK4 step i (full[0] == the t=0 initial row).
    return [full[i] for i in range(len(full)) if i == 0 or i % SAMPLE_EVERY == 0]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()

    rows = integrate_sampled()
    lines = ["t_s,speed_mps,gamma_deg,downrange_m,altitude_m"]
    for t, v, gamma, x, h in rows:
        lines.append(f"{t:.4f},{v:.6f},{math.degrees(gamma):.6f},{x:.6f},{h:.6f}")
    text = "\n".join(lines) + "\n"

    if args.write:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(text, encoding="utf-8")
        print(f"wrote {OUT} ({len(rows)} rows)")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
