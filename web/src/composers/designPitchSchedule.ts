/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
/**
 * Design-only θ(t) pitch-schedule shaper — TS port (J-GNC-PITCHTAB,
 * SR-GUI-PITCHPROG-003).
 *
 * Mirrors `tools/design_pitch_schedule.py` (which reuses the shared
 * `tools/_gravity_turn_ode.py` integrator) so the operator can seed the
 * Tabulated editor from a physically-grounded gravity-turn arc directly in the
 * browser, without a round-trip. The REAL 6-DOF physics still runs in the
 * signed sim / on the board — this is a design-time convenience only (Rule #6).
 *
 * Physics (Zarchan, "Tactical & Strategic Missile Guidance", 6th ed., Ch.12):
 *   dV/dt     = aT - g·sin(γ)
 *   dγ/dt     = -(g/V)·cos(γ)
 *   dx/dt     = V·cos(γ)
 *   dh/dt     = V·sin(γ)
 * integrated with fixed-step RK4. Deterministic (Rule #20): pure math, no RNG.
 */
import type { PitchScheduleRow } from "@/types/gnc";
import { MAX_PITCH_SCHEDULE_POINTS } from "@/types/gnc";
import {
  PITCH_SCHEDULE_MAX_DEG,
  PITCH_SCHEDULE_MIN_DEG,
} from "@/composers/pitchSchedule";

/** Standard gravity (m/s²) — matches the C++ core kStandardGravity and the
 *  Python `_gravity_turn_ode.G0`. */
const G0 = 9.80665;
/** Integration step (s) — matches `design_pitch_schedule.DT`. */
const DT = 0.05;

const DEG = 180 / Math.PI;
const RAD = Math.PI / 180;

/** Design inputs. `targetApogeeM`, when set, overrides `thrust` via a
 *  deterministic bisection so the arc altitude at `tEndS` hits the target. */
export interface DesignPitchScheduleInput {
  /** Number of schedule knots (2..16). */
  knots: number;
  /** Launch flight-path angle above horizon (deg). */
  gamma0Deg: number;
  /** Post-rail speed (m/s, > 0). */
  v0Mps?: number;
  /** Along-velocity thrust accel (m/s²). Ignored when `targetApogeeM` is set. */
  thrustMps2?: number;
  /** Schedule horizon / boost duration (s, > 0). */
  tEndS: number;
  /** Optional: solve thrust to reach this apogee at `tEndS`. */
  targetApogeeM?: number | null;
}

type State = readonly [v: number, gammaRad: number, x: number, h: number];
type TrajRow = readonly [t: number, v: number, gammaRad: number, x: number, h: number];

function deriv(s: State, aThrust: number): State {
  const v = Math.max(s[0], 1e-6);
  const gamma = s[1];
  return [
    aThrust - G0 * Math.sin(gamma),
    -(G0 / v) * Math.cos(gamma),
    v * Math.cos(gamma),
    v * Math.sin(gamma),
  ];
}

function rk4Step(s: State, dt: number, aThrust: number): State {
  const k1 = deriv(s, aThrust);
  const s2: State = [s[0] + 0.5 * dt * k1[0], s[1] + 0.5 * dt * k1[1], s[2] + 0.5 * dt * k1[2], s[3] + 0.5 * dt * k1[3]];
  const k2 = deriv(s2, aThrust);
  const s3: State = [s[0] + 0.5 * dt * k2[0], s[1] + 0.5 * dt * k2[1], s[2] + 0.5 * dt * k2[2], s[3] + 0.5 * dt * k2[3]];
  const k3 = deriv(s3, aThrust);
  const s4: State = [s[0] + dt * k3[0], s[1] + dt * k3[1], s[2] + dt * k3[2], s[3] + dt * k3[3]];
  const k4 = deriv(s4, aThrust);
  return [
    s[0] + (dt / 6) * (k1[0] + 2 * k2[0] + 2 * k3[0] + k4[0]),
    s[1] + (dt / 6) * (k1[1] + 2 * k2[1] + 2 * k3[1] + k4[1]),
    s[2] + (dt / 6) * (k1[2] + 2 * k2[2] + 2 * k3[2] + k4[2]),
    s[3] + (dt / 6) * (k1[3] + 2 * k2[3] + 2 * k3[3] + k4[3]),
  ];
}

function integrate(
  gamma0Rad: number,
  v0: number,
  tEnd: number,
  aThrust: number,
): TrajRow[] {
  let s: State = [v0, gamma0Rad, 0, 0];
  const traj: TrajRow[] = [[0, s[0], s[1], s[2], s[3]]];
  const n = Math.round(tEnd / DT);
  for (let i = 1; i <= n; i += 1) {
    s = rk4Step(s, DT, aThrust);
    traj.push([i * DT, s[0], s[1], s[2], s[3]]);
  }
  return traj;
}

const THRUST_LO = 5.0;
const THRUST_HI = 400.0;
const BISECT_ITERS = 60;

/** Deterministic bisection on thrust so the arc altitude at `tEnd` equals
 *  `targetApogeeM`. Altitude is monotone in thrust ⇒ convergent (Rule #20). */
function solveThrustForApogee(
  targetApogeeM: number,
  gamma0Rad: number,
  v0: number,
  tEnd: number,
): number {
  const alt = (aThrust: number): number => {
    const traj = integrate(gamma0Rad, v0, tEnd, aThrust);
    return traj[traj.length - 1][4];
  };
  if (alt(THRUST_HI) < targetApogeeM) return THRUST_HI;
  if (alt(THRUST_LO) > targetApogeeM) return THRUST_LO;
  let lo = THRUST_LO;
  let hi = THRUST_HI;
  for (let i = 0; i < BISECT_ITERS; i += 1) {
    const mid = 0.5 * (lo + hi);
    if (alt(mid) < targetApogeeM) lo = mid;
    else hi = mid;
  }
  return 0.5 * (lo + hi);
}

function round6(x: number): number {
  return Math.round(x * 1e6) / 1e6;
}

function clamp(x: number, lo: number, hi: number): number {
  return x < lo ? lo : x > hi ? hi : x;
}

/**
 * Design a Tabulated θ(t) schedule by sampling a gravity-turn arc at `knots`
 * evenly-spaced times. Returns strictly-increasing rows within the ±90°
 * envelope, ready to write onto the GNC draft.
 */
export function designPitchSchedule(
  input: DesignPitchScheduleInput,
): PitchScheduleRow[] {
  const knots = Math.trunc(input.knots);
  if (knots < 2) throw new Error("knots must be >= 2");
  if (knots > MAX_PITCH_SCHEDULE_POINTS)
    throw new Error(`knots ${knots} > cap ${MAX_PITCH_SCHEDULE_POINTS}`);
  if (!(input.tEndS > 0)) throw new Error("tEndS must be > 0");

  const v0 = input.v0Mps ?? 30.0;
  const gamma0Rad = input.gamma0Deg * RAD;
  let aThrust = input.thrustMps2 ?? 40.0;
  if (input.targetApogeeM != null) {
    if (!(input.targetApogeeM > 0)) throw new Error("targetApogeeM must be > 0");
    aThrust = solveThrustForApogee(input.targetApogeeM, gamma0Rad, v0, input.tEndS);
  }

  const traj = integrate(gamma0Rad, v0, input.tEndS, aThrust);
  const nSteps = traj.length - 1;
  const rows: PitchScheduleRow[] = [];
  for (let k = 0; k < knots; k += 1) {
    const frac = k / (knots - 1);
    const idx = Math.min(Math.round(frac * nSteps), nSteps);
    const row = traj[idx];
    rows.push({
      timeS: round6(row[0]),
      pitchDeg: round6(
        clamp(row[2] * DEG, PITCH_SCHEDULE_MIN_DEG, PITCH_SCHEDULE_MAX_DEG),
      ),
    });
  }
  // Guarantee strictly-increasing times (short horizons can tie adjacent knots).
  for (let i = 1; i < rows.length; i += 1) {
    if (rows[i].timeS <= rows[i - 1].timeS) {
      rows[i] = { timeS: round6(rows[i - 1].timeS + 1e-3), pitchDeg: rows[i].pitchDeg };
    }
  }
  return rows;
}
