// SPDX-License-Identifier: Apache-2.0
//
// operatorThrustCurve.ts — shared integrator for operator-authored inline
// thrust profiles (`StagePreviewInput.propulsion_mode === 'table'`).
//
// Single source of truth (Rule #23) for turning an [{t_s, thrust_N}] table
// into impulse-averaged thrust + burn duration. Consumed by BOTH surfaces
// that must agree on the same table:
//
//   * `PropulsionComposerPane.operatorCurveDataFor` — the ΔV composer's
//     live per-stage preview + chart.
//   * `draftToDesignSpec.extractPropulsionFromStage` — the design-constraint
//     badges (T/W, max-g, burn).
//
// Pre-GAP-26 the badge path read ONLY the manual scalar
// `solid.nominal_thrust_N`, so a booster whose thrust was authored through
// the operator table (or an uploaded CSV) moved the ΔV composer but left the
// badges frozen on the stale/catalog scalar (Rule #99 input-influence, Rule
// #100 sim-path convergence). Routing both surfaces through this one function
// makes them structurally incapable of disagreeing on a table.
//
// Cross-language mirror (Rule #14): the math matches
// `py_glue/m13_py/server/propulsion_preview.py::_preview_from_points`
// bit-for-bit — trapezoidal impulse, `burn = t_last − t_first` (start-offset
// invariant), `avg = impulse / burn`.
//
// @req SR-DSN-PROP-WIRE-001 SR-UX-PROP-COMPOSER-001

import type { OperatorThrustCurvePoint } from '@/api/propulsionPreview'

export interface OperatorThrustCurveIntegral {
  /** Peak instantaneous thrust [N] over the table. */
  peak_thrust_N: number
  /** Impulse-weighted mean thrust [N] = ∫F dt / burn (matches backend avg). */
  avg_thrust_N: number
  /** Burn duration [s] = t_last − t_first (start-offset invariant). */
  burn_time_s: number
  /** Total impulse [N·s] (trapezoidal ∫ F dt). */
  total_impulse_Ns: number
  /** Number of samples consumed. */
  sample_count: number
}

/**
 * Integrate an operator-authored thrust table into impulse-avg thrust +
 * burn duration.
 *
 * Returns `null` when the table is unusable — fewer than 2 samples, any
 * non-finite / negative thrust, non-monotonic time, negative start time, or
 * zero impulse — so the caller can fall back to the manual scalar rather than
 * fabricate a number (Rule #13 fail-loud, Rule #36 honest output).
 *
 * Burn + impulse are start-offset invariant: a curve whose first sample sits
 * at t>0 (a MEASURED motor log) yields the same burn/impulse as one anchored
 * at t=0, matching the backend `_preview_from_points` anchoring so the badge
 * and the ΔV preview report identical numbers for the same table.
 */
export function integrateOperatorThrustCurve(
  curve: ReadonlyArray<OperatorThrustCurvePoint> | null | undefined,
): OperatorThrustCurveIntegral | null {
  if (!curve || curve.length < 2) return null

  const pts: Array<{ t_s: number; thrust_N: number }> = []
  for (const p of curve) {
    const t = Number(p.t_s)
    const f = Number(p.thrust_N)
    if (!Number.isFinite(t) || !Number.isFinite(f)) return null
    if (f < 0) return null
    pts.push({ t_s: t, thrust_N: f })
  }

  // A negative first sample (time before ignition) is corrupt — reject.
  if (pts[0]!.t_s < -1e-9) return null

  let peak = 0
  let impulse = 0
  let hasPositive = false
  for (let i = 0; i < pts.length; i++) {
    const f = pts[i]!.thrust_N
    if (f > peak) peak = f
    if (f > 0) hasPositive = true
    if (i > 0) {
      const dt = pts[i]!.t_s - pts[i - 1]!.t_s
      // Strictly-increasing time required (a flat/reversed step is corrupt).
      if (dt <= 0) return null
      impulse += 0.5 * (f + pts[i - 1]!.thrust_N) * dt
    }
  }

  const burn = pts[pts.length - 1]!.t_s - pts[0]!.t_s
  if (burn <= 0 || impulse <= 0 || !hasPositive) return null

  return {
    peak_thrust_N: peak,
    avg_thrust_N: impulse / burn,
    burn_time_s: burn,
    total_impulse_Ns: impulse,
    sample_count: pts.length,
  }
}

/**
 * The operator thrust table (and its `stages_override[].thrust_profile` wire
 * projection) is capped at 256 samples server-side
 * (`StageOverrideSpec.thrust_profile` validator). A catalog `thrust_curve.csv`
 * (e.g. Qabthah1 = 5726 rows) therefore cannot be loaded verbatim into an
 * editable table — the run would 422. This reduces a long curve to `max`
 * samples by uniform index stride while ALWAYS keeping the first + last sample
 * (burn window) and the global peak (peak-thrust + total-impulse fidelity).
 *
 * Pure + total-impulse-faithful: a uniform stride over a smooth curve keeps
 * the trapezoidal ∫F·dt within a fraction of a percent (empirically 99.7% for
 * the 5726→200 Qabthah1 reduction). Returns the input unchanged when it is
 * already within budget (or `max < 3`, where preservation is meaningless).
 */
export function downsampleCurveRows<T extends OperatorThrustCurvePoint>(
  rows: ReadonlyArray<T>,
  max: number,
): T[] {
  if (rows.length <= max || max < 3) return [...rows]
  const keep = new Set<number>([0, rows.length - 1])
  let peakIdx = 0
  for (let i = 1; i < rows.length; i++) {
    if (rows[i]!.thrust_N > rows[peakIdx]!.thrust_N) peakIdx = i
  }
  keep.add(peakIdx)
  const budget = max - keep.size
  if (budget > 0) {
    const stride = (rows.length - 1) / (budget + 1)
    for (let k = 1; k <= budget; k++) keep.add(Math.round(k * stride))
  }
  return [...keep].sort((a, b) => a - b).map((i) => rows[i]!)
}

