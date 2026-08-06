#!/usr/bin/env python3
"""design_pitch_schedule.py — design-only θ(t) pitch-schedule shaper.

SR-GUI-PITCHPROG-003 (@req SR-GUI-PITCHPROG-003). Generates a physically-grounded
Tabulated pitch-program schedule (``schedule_time_s`` / ``schedule_pitch_deg``)
by sampling a flat-Earth
gravity-turn trajectory at ``n`` evenly-spaced knots. The operator seeds the
Tabulated editor from this, then edits freely — the REAL 6-DOF physics still runs
in the signed sim / on the board (this tool never touches flight code, Rule #6).

Reuses the SHARED gravity-turn integrator (``tools/_gravity_turn_ode``) — the
SAME ODE the frozen Rule #19 baseline consumes (Rule #23). Deterministic:
same inputs → same schedule, no RNG / wall clock (Rule #20).

Two objectives:

  * shape (default): integrate the gravity turn with the given launch angle /
    thrust / speed and sample gamma(t). The θ knots are ABSOLUTE above the
    horizon (matching PitchProgramConfig::schedule_pitch_deg semantics).

  * target apogee (``--target-apogee-m``): deterministic bisection on the thrust
    accel so the powered-arc altitude at ``--t-end`` equals the target, THEN
    sample gamma(t). Higher thrust → higher arc, so altitude is monotone in
    thrust and bisection converges.

Output (``--json``, default): ``{"schedule_time_s": [...],
"schedule_pitch_deg": [...]}`` — the exact wire field names the server schema
(``pitch_program_schedule_s`` / ``_deg``) and the UI consume.

Usage:
  python3 tools/design_pitch_schedule.py --knots 5 --gamma0-deg 85 --t-end 12
  python3 tools/design_pitch_schedule.py --target-apogee-m 4000 --t-end 12 --knots 6
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _gravity_turn_ode import G0, integrate  # noqa: E402  (shared ODE, Rule #23)

# Envelope constants (mirror the C++ PitchProgramConfig sanitiser + Rule #32).
MAX_SCHEDULE_POINTS = 16       # == PitchProgramConfig::kMaxSchedulePoints
PITCH_MIN_DEG = -90.0
PITCH_MAX_DEG = 90.0
DT = 0.05                      # s integration step (matches the baseline)

# Deterministic bisection bounds for the target-apogee thrust solve.
_THRUST_LO_MPS2 = 5.0
_THRUST_HI_MPS2 = 400.0
_BISECT_ITERS = 60             # 60 halvings ⇒ ~4e-16 relative — deterministic


def _clamp(value: float, lo: float, hi: float) -> float:
    return lo if value < lo else (hi if value > hi else value)


def sample_gamma_schedule(
    gamma0_deg: float,
    v0_mps: float,
    a_thrust_mps2: float,
    t_end_s: float,
    n_knots: int,
) -> tuple[list[float], list[float]]:
    """Integrate the gravity turn and sample gamma(t) at ``n_knots`` evenly
    spaced times over ``[0, t_end_s]``. Returns paired (times, pitches_deg)
    with strictly-increasing times and pitches clamped to the ±90° envelope."""
    if n_knots < 2:
        raise ValueError("n_knots must be >= 2 (a schedule needs >= 2 knots)")
    if n_knots > MAX_SCHEDULE_POINTS:
        raise ValueError(f"n_knots {n_knots} > cap {MAX_SCHEDULE_POINTS}")
    if not (t_end_s > 0.0):
        raise ValueError("t_end_s must be > 0")

    traj = integrate(math.radians(gamma0_deg), v0_mps, DT, t_end_s,
                     a_thrust_mps2, G0)
    n_steps = len(traj) - 1  # traj[0] is the t=0 row
    times: list[float] = []
    pitches: list[float] = []
    for k in range(n_knots):
        # Evenly spaced knots include both endpoints (t=0 and t=t_end).
        frac = k / (n_knots - 1)
        idx = int(round(frac * n_steps))
        idx = min(idx, n_steps)
        t_s, _v, gamma_rad, _x, _h = traj[idx]
        times.append(round(t_s, 6))
        pitches.append(round(_clamp(math.degrees(gamma_rad),
                                    PITCH_MIN_DEG, PITCH_MAX_DEG), 6))
    # Guarantee strictly-increasing times (rounding can tie adjacent knots for
    # very short horizons) — the C++ sanitiser + server validator require it.
    for i in range(1, len(times)):
        if times[i] <= times[i - 1]:
            times[i] = round(times[i - 1] + 1e-3, 6)
    return times, pitches


def solve_thrust_for_apogee(
    target_apogee_m: float,
    gamma0_deg: float,
    v0_mps: float,
    t_end_s: float,
) -> float:
    """Deterministic bisection on the along-velocity thrust accel so the
    gravity-turn altitude at ``t_end_s`` equals ``target_apogee_m``. Altitude
    is monotone increasing in thrust, so bisection converges (Rule #20)."""
    if not (target_apogee_m > 0.0):
        raise ValueError("target_apogee_m must be > 0")
    gamma0_rad = math.radians(gamma0_deg)

    def altitude_at_end(a_thrust: float) -> float:
        traj = integrate(gamma0_rad, v0_mps, DT, t_end_s, a_thrust, G0)
        return traj[-1][4]  # h_m of the final row

    lo, hi = _THRUST_LO_MPS2, _THRUST_HI_MPS2
    # If even max thrust cannot reach the target within the window, return hi
    # (best-effort, still deterministic — the operator sees the shortfall).
    if altitude_at_end(hi) < target_apogee_m:
        return hi
    if altitude_at_end(lo) > target_apogee_m:
        return lo
    for _ in range(_BISECT_ITERS):
        mid = 0.5 * (lo + hi)
        if altitude_at_end(mid) < target_apogee_m:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def design_schedule(
    n_knots: int = 5,
    gamma0_deg: float = 85.0,
    v0_mps: float = 30.0,
    a_thrust_mps2: float = 40.0,
    t_end_s: float = 12.0,
    target_apogee_m: float | None = None,
) -> dict[str, list[float]]:
    """Top-level designer. Returns the wire dict."""
    if target_apogee_m is not None:
        a_thrust_mps2 = solve_thrust_for_apogee(
            target_apogee_m, gamma0_deg, v0_mps, t_end_s)
    times, pitches = sample_gamma_schedule(
        gamma0_deg, v0_mps, a_thrust_mps2, t_end_s, n_knots)
    return {"schedule_time_s": times, "schedule_pitch_deg": pitches}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--knots", type=int, default=5,
                    help="number of schedule knots (2..16)")
    ap.add_argument("--gamma0-deg", type=float, default=85.0,
                    help="launch flight-path angle above horizon (deg)")
    ap.add_argument("--v0", type=float, default=30.0,
                    help="post-rail speed (m/s, > 0)")
    ap.add_argument("--thrust", type=float, default=40.0,
                    help="along-velocity thrust accel (m/s^2)")
    ap.add_argument("--t-end", type=float, default=12.0,
                    help="schedule horizon / boost duration (s)")
    ap.add_argument("--target-apogee-m", type=float, default=None,
                    help="optional: solve thrust to hit this apogee at --t-end")
    ap.add_argument("--json", action="store_true", default=True,
                    help="emit JSON (default)")
    args = ap.parse_args()

    schedule = design_schedule(
        n_knots=args.knots,
        gamma0_deg=args.gamma0_deg,
        v0_mps=args.v0,
        a_thrust_mps2=args.thrust,
        t_end_s=args.t_end,
        target_apogee_m=args.target_apogee_m,
    )
    print(json.dumps(schedule, separators=(",", ":"), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
