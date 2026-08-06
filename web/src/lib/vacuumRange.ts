// SPDX-License-Identifier: Apache-2.0
// web/src/lib/vacuumRange.ts
/**
 * J-REPORT-DISP Work B — vacuum-range analytical reference (pure helper).
 *
 * The reference report (`6DOF_v2_130/report_generator.py::_build_summary_text`)
 * prints two analytical yard-sticks next to the achieved range so the
 * reader can sanity-check the 6-DOF result against closed-form ballistics:
 *
 *   - **vacuum range** at the launch elevation θ:  R = v²·sin(2θ)/g
 *   - **max vacuum range** (optimal 45°):          R_max = v²/g
 *
 * These are the flat-earth, drag-free, point-mass ballistic identities
 * (Zarchan Ch.1; any exterior-ballistics text). They are NOT a
 * prediction of where THIS rocket lands — a real flight bleeds energy to
 * drag and flies a curved-earth arc, so the achieved range is ALWAYS
 * below the vacuum figure. The value is as a rationality bound: if the
 * 6-DOF "achieved range" ever EXCEEDS the vacuum range for its own
 * burnout speed, something is wrong (energy created from nothing). That
 * is exactly the Rule #34 use — a design-time estimate that frames the
 * runtime truth, explicitly flagged ESTIMATE, never presented as the
 * simulator's answer.
 *
 * `v` is the burnout / peak speed the vehicle actually reached (from
 * telemetry — Rule #37 derived, not a hand-typed spec number). `θ` is
 * the launch elevation (° from horizontal — the canonical
 * operator-facing convention, AGENTS.md §6.5). `g` defaults to standard
 * gravity but is a parameter so the caller can pass a site value.
 *
 * Every function returns `null` on non-finite / out-of-envelope input
 * (Rule #36 — the card renders "—", never a fabricated zero). Pure, no
 * I/O, deterministic (Rule #20).
 *
 * @req Rule #34 Rule #36 Rule #37 Rule #23 Rule #20
 */

/** Standard gravity (m/s²), CODATA. */
export const STANDARD_GRAVITY_M_S2 = 9.80665

/**
 * Peak (burnout) speed from a telemetry stream: the largest finite
 * `samples[].speed`. Returns `null` for an empty / all-non-finite
 * stream (Rule #36). The reference uses burnout speed; peak speed is
 * the closest honest proxy we have without a burnout-tagged sample and
 * for a boost-then-coast profile the two coincide at burnout.
 */
export function peakSpeedMps(
  samples: readonly { speed: number }[],
): number | null {
  let peak = -Infinity
  for (const s of samples) {
    if (typeof s.speed === 'number' && Number.isFinite(s.speed) && s.speed > peak) {
      peak = s.speed
    }
  }
  return peak > -Infinity && peak >= 0 ? peak : null
}

/**
 * Vacuum range (m) at launch elevation `elevationDeg` for burnout speed
 * `vMps`:  R = v²·sin(2θ)/g. Returns `null` when either input is
 * non-finite, v < 0, or θ outside (0, 90) — a horizontal or vertical
 * shot has zero/degenerate range and the card shows "—" (Rule #36).
 */
export function vacuumRangeM(
  vMps: number,
  elevationDeg: number,
  g: number = STANDARD_GRAVITY_M_S2,
): number | null {
  if (!Number.isFinite(vMps) || !Number.isFinite(elevationDeg) || !Number.isFinite(g)) {
    return null
  }
  if (vMps < 0 || g <= 0 || elevationDeg <= 0 || elevationDeg >= 90) return null
  const twoThetaRad = (2 * elevationDeg * Math.PI) / 180
  return (vMps * vMps * Math.sin(twoThetaRad)) / g
}

/**
 * Maximum vacuum range (m) — the 45° optimum:  R_max = v²/g. Returns
 * `null` for non-finite / negative v (Rule #36).
 */
export function maxVacuumRangeM(
  vMps: number,
  g: number = STANDARD_GRAVITY_M_S2,
): number | null {
  if (!Number.isFinite(vMps) || !Number.isFinite(g) || vMps < 0 || g <= 0) {
    return null
  }
  return (vMps * vMps) / g
}

/**
 * The full reference bundle for the card. `achievedRangeM` is the real
 * 6-DOF peak range (from the envelope report) — passed through so the
 * card can show the three side by side and compute the efficiency
 * fraction (achieved / vacuum). `efficiencyPct` is `null` when the
 * vacuum figure is unavailable or zero (Rule #36). If the achieved
 * range EXCEEDS the vacuum bound, `exceedsVacuum` is `true` — a loud
 * Rule #38 signal that the achieved number is non-physical for that
 * burnout speed (the card renders it as a warning, not silently).
 */
export interface VacuumRangeReference {
  peakSpeedMps: number | null
  elevationDeg: number | null
  vacuumRangeM: number | null
  maxVacuumRangeM: number | null
  achievedRangeM: number | null
  efficiencyPct: number | null
  exceedsVacuum: boolean
}

export function vacuumRangeReference(
  samples: readonly { speed: number }[],
  elevationDeg: number | null,
  achievedRangeM: number | null,
  g: number = STANDARD_GRAVITY_M_S2,
): VacuumRangeReference {
  const v = peakSpeedMps(samples)
  const elev =
    typeof elevationDeg === 'number' && Number.isFinite(elevationDeg)
      ? elevationDeg
      : null
  const vac = v != null && elev != null ? vacuumRangeM(v, elev, g) : null
  const vacMax = v != null ? maxVacuumRangeM(v, g) : null
  const achieved =
    typeof achievedRangeM === 'number' && Number.isFinite(achievedRangeM)
      ? achievedRangeM
      : null

  let efficiencyPct: number | null = null
  let exceedsVacuum = false
  if (vac != null && vac > 0 && achieved != null) {
    efficiencyPct = (achieved / vac) * 100
    exceedsVacuum = achieved > vac
  }

  return {
    peakSpeedMps: v,
    elevationDeg: elev,
    vacuumRangeM: vac,
    maxVacuumRangeM: vacMax,
    achievedRangeM: achieved,
    efficiencyPct,
    exceedsVacuum,
  }
}
