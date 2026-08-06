// SPDX-License-Identifier: Apache-2.0
// web/src/lib/stagePropulsionTimeline.ts
/**
 * J-REPORT-DISP Work B — per-stage propulsion timeline (pure helper).
 *
 * The reference report (`6DOF_v2_130/report_generator.py::_page_thrust_curve`)
 * prints a per-stage table: for each motor burn it lists the ignition
 * time, the burnout time, the burn duration and the propellant it spent.
 * JIHAD had the aggregate `PropulsionReport` (burn_time / total_impulse /
 * propellant_consumed) but NOT the per-burn breakdown, so a 2-stage /
 * multi-pulse / dual-thrust run collapsed to a single row.
 *
 * This helper reconstructs the breakdown from the telemetry stream that
 * is ALREADY on the wire — `samples[].thrust` + `samples[].mass` +
 * `samples[].mass_flow` — with **zero backend change** (Rule #16: the
 * consumer was the gap). It is deliberately a display-time DERIVATION,
 * not a fabricated field:
 *
 *   - ignition / burnout times come from the thrust on/off edges (the
 *     same deadband thresholds `stageEventDetection.ts` already uses, so
 *     the table and the chart's stage markers agree — Rule #23).
 *   - impulse per burn is the trapezoidal ∫F dt over the burn window
 *     (identical convention to the Python `total_impulse_Ns`).
 *   - propellant per burn is the mass DELTA across the window
 *     (`mass[start] − mass[end]`) when absolute mass is present, else
 *     the ∫ṁ dt of `mass_flow`. When NEITHER is present the field is
 *     `null` — the table renders "—", never a fabricated zero
 *     (Rule #36 / Rule #37 — derived-or-absent, never invented).
 *
 * A single-stage run yields exactly one burn window; the caller can
 * choose to hide the table when `windows.length <= 1` (no per-stage
 * story to tell) — see `Mc… .vue` consumer. The helper itself always
 * returns every window it finds (Rule #36 — the consumer decides
 * disclosure, the helper never lies about what happened).
 *
 * Determinism: pure, O(n) in samples, no I/O, no RNG (Rule #20).
 *
 * @req Rule #16 Rule #23 Rule #34 Rule #36 Rule #37 Rule #91
 */
import type { TelemetrySample } from '@/lib/mock-telemetry'
import {
  IGNITION_OFF_THRUST_N,
  IGNITION_ON_THRUST_N,
} from '@/lib/stageEventDetection'

/**
 * One reconstructed motor-burn window. `index` is 1-based (burn #1,
 * #2, …) — it is NOT the vehicle stage id (the wire doesn't expose a
 * per-sample stage index on `TelemetrySample`), it is the ordinal of
 * the thrust pulse in time order. For a classic cold-staged 2-stage
 * rocket the ordinals line up with the stages; for a multi-pulse SRM
 * they line up with the pulses. The label makes this explicit.
 */
export interface BurnWindow {
  /** 1-based ordinal of this thrust pulse in time order. */
  index: number
  /** Time of the first sample with thrust above the on-threshold (s). */
  ignitionTimeS: number
  /** Time of the first sample after the pulse drops below off-threshold (s). */
  burnoutTimeS: number
  /** burnoutTimeS − ignitionTimeS (s). */
  burnDurationS: number
  /** Peak thrust observed inside the window (N). */
  peakThrustN: number
  /** ∫F dt over the window via trapezoid (N·s). */
  impulseNs: number
  /**
   * Propellant spent in the window (kg): mass[start] − mass[end] when
   * absolute mass is present, else ∫ṁ dt of `mass_flow`, else `null`
   * (source has neither — Rule #36, never a fabricated zero).
   */
  propellantKg: number | null
}

/** Trapezoidal integral of y over the (already time-ordered) x grid. */
function trapz(xs: readonly number[], ys: readonly number[]): number {
  let acc = 0
  for (let i = 1; i < xs.length; i++) {
    const dt = xs[i] - xs[i - 1]
    if (dt > 0) acc += 0.5 * (ys[i] + ys[i - 1]) * dt
  }
  return acc
}

/**
 * Reconstruct every motor-burn window from a telemetry stream. Returns
 * an empty array when there is no thrust above {@link IGNITION_ON_THRUST_N}
 * anywhere in the run (unpowered glide / ballistic passthrough) — the
 * caller hides the section (Rule #36). Never throws on ragged input.
 *
 * A "window" opens at the first sample whose thrust crosses ABOVE the
 * on-threshold and closes at the first subsequent sample whose thrust
 * falls BELOW the off-threshold (or at the last sample if the motor is
 * still burning at cutoff). The deadband between the two thresholds
 * matches `stageEventDetection.ts`, so this table and the chart's
 * ignition/burnout markers never disagree.
 */
export function reconstructBurnWindows(
  samples: readonly TelemetrySample[],
): BurnWindow[] {
  if (samples.length < 2) return []

  const windows: BurnWindow[] = []
  let open = false
  let startIdx = 0
  let ordinal = 0

  const closeWindow = (endIdx: number): void => {
    // Slice the [startIdx, endIdx] window inclusive.
    const seg = samples.slice(startIdx, endIdx + 1)
    if (seg.length === 0) return
    const ts = seg.map((s) => s.t)
    const thrust = seg.map((s) => (Number.isFinite(s.thrust) ? s.thrust : 0))
    const impulseNs = trapz(ts, thrust)
    const peakThrustN = thrust.reduce((m, v) => (v > m ? v : m), 0)

    // Propellant: prefer absolute-mass delta (most honest — it is the
    // real mass the integrator removed), fall back to ∫ṁ dt, else null.
    let propellantKg: number | null = null
    const massStart = seg[0].mass
    const massEnd = seg[seg.length - 1].mass
    if (
      typeof massStart === 'number' &&
      typeof massEnd === 'number' &&
      Number.isFinite(massStart) &&
      Number.isFinite(massEnd) &&
      massStart >= massEnd
    ) {
      propellantKg = massStart - massEnd
    } else {
      const flows = seg.map((s) =>
        typeof s.mass_flow === 'number' && Number.isFinite(s.mass_flow)
          ? s.mass_flow
          : NaN,
      )
      if (flows.every((f) => Number.isFinite(f))) {
        propellantKg = trapz(ts, flows as number[])
      }
    }

    ordinal += 1
    windows.push({
      index: ordinal,
      ignitionTimeS: seg[0].t,
      burnoutTimeS: seg[seg.length - 1].t,
      burnDurationS: seg[seg.length - 1].t - seg[0].t,
      peakThrustN,
      impulseNs,
      propellantKg,
    })
  }

  for (let i = 0; i < samples.length; i++) {
    const thrust = Number.isFinite(samples[i].thrust) ? samples[i].thrust : 0
    if (!open && thrust > IGNITION_ON_THRUST_N) {
      open = true
      startIdx = i
    } else if (open && thrust < IGNITION_OFF_THRUST_N) {
      // The pulse just ended at sample i (below off-threshold). Close
      // the window at i-1 (last burning sample) — but keep i's time as
      // the honest burnout instant. Use i as the closing index so the
      // burnout time is the first off-sample (matches ignition/burnout
      // marker semantics in stageEventDetection).
      closeWindow(i)
      open = false
    }
  }
  // Motor still burning at the final sample → close at the end.
  if (open) closeWindow(samples.length - 1)

  return windows
}

/**
 * Aggregate cross-check: the sum of per-window impulse should be close
 * to the aggregate `PropulsionReport.total_impulse_Ns`. Exposed so the
 * consumer can surface a Rule #38 "consistency" hint if the two drift
 * (e.g. history subsampled coarser than the burn). Pure.
 */
export function totalImpulseNs(windows: readonly BurnWindow[]): number {
  return windows.reduce((acc, w) => acc + w.impulseNs, 0)
}

/** Sum of per-window propellant, or `null` if any window is unknown. */
export function totalPropellantKg(
  windows: readonly BurnWindow[],
): number | null {
  let acc = 0
  for (const w of windows) {
    if (w.propellantKg == null) return null
    acc += w.propellantKg
  }
  return acc
}
