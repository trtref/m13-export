// SPDX-License-Identifier: Apache-2.0
//
// useCpCgMarkers.ts — Pure-logic composable that converts resolved static-
// stability output into ready-to-render Centre-of-Pressure / Centre-of-Gravity
// marker positions, in the **world-space coordinate frame** that
// `buildRocket.ts` uses (rocket centred at origin, nose along +Y, body
// radius on +X).
//
// CATEGORY: design_only (DAL D — design-time visualisation).
//
// Inputs (all reactive refs):
//   - `designSpec`         — the live `DesignSpec` (WASM value object).
//                            Powers ref length, body radius, and acts as
//                            the "is the operator still authoring?" gate.
//   - `staticMarginFull`   — catalog-aero or live-WASM full-propellant result.
//   - `staticMarginDry`    — catalog-aero or live-WASM burnout result.
//
// Output:
//   - `markers` ComputedRef<CpCgMarkers | null> — null while WASM is
//     still loading or the spec is invalid. Populated atomically once
//     the two authority-resolved results land.
//
// Coordinate maths (matches `useRocketHotspots.axialToWorld`):
//
//   The visual frame from `buildRocket.ts` puts:
//     yTail   = -total/2     (tail end)
//     yNoseTip = +total/2    (nose tip)
//
//   The stability result returns `x_cp_m_from_nose` and `x_cg_m_from_nose`
//   (axial distance from the nose tip), so:
//
//     y_world = (total / 2) - x_from_nose_m
//
//   We use `nose.length_m + body.length_m` as the total length so the
//   markers land in the same frame the procedural builder uses. Both
//   come from the same `VehicleDraft` via `vehicleDraftToSpec` and
//   `vehicleDraftToDesignSpec` so they stay in lockstep.
//
// Stability classification (shared with Page19Review through
// `classifyStaticMarginBand`):
//
//   |       SM (cal)      | classification | colour band      |
//   |---------------------|----------------|------------------|
//   | < 0.0               | 'unstable'     | danger  (red)    |
//   | [0.0, 1.0)          | 'marginal'     | warning (amber)  |
//   | [1.0, 2.5]          | 'ok'           | success (green)  |
//   | (2.5, 4.0]          | 'high'         | warning (amber)  |
//   | > 4.0               | 'over-stable'  | warning (amber)  |
//   | unknown / non-finite| 'unknown'      | muted            |
//
// The vehicle must be stable in BOTH wet and dry conditions — the worst
// of the two drives the badge colour. CG migrates aft as propellant burns
// for centre-tank designs (most amateur HPR), so dry is usually safer;
// the inverse is true for tactical missiles with forward-bias designs,
// hence we keep both visible.
//
// @req SR-DSN-CPCG-MARKER-001

import { computed, type ComputedRef, type Ref } from 'vue'

import type { DesignSpec, StaticMarginResult } from '@/lib/wasm/types'
import {
  classifyStaticMarginBand,
  worstCaseLoadingIsFull,
  type StaticMarginBand,
} from '@/composers/staticMarginState'

// ──────────────────────────────────────────────────────────────────────────
// Public types
// ──────────────────────────────────────────────────────────────────────────

/**
 * Stability classification — string union so the consuming component can
 * use it directly as a CSS class suffix or a lookup key without a runtime
 * map. The union is owned by `staticMarginState.ts` so the card and overlay
 * cannot drift independently.
 */
export type StabilityClass = StaticMarginBand

/**
 * One CP/CG pair at a single propellant loading.
 *
 * - `*WorldY_m`: world-space Y coordinate (centred frame; positive = toward
 *   the nose, negative = toward the tail). Multiply nothing — the value
 *   is already in scene units (1 unit = 1 metre).
 * - `*FromNose_m`: raw axial distance from the nose tip in metres,
 *   straight from the resolved result. Useful for label text without
 *   an extra coordinate conversion.
 */
export interface CpCgPair {
  /** Centre of pressure — world Y in scene units (metres). */
  cpWorldY_m: number
  /** Centre of gravity — world Y in scene units (metres). */
  cgWorldY_m: number
  /** CP axial distance from nose tip (metres). */
  cpFromNose_m: number
  /** CG axial distance from nose tip (metres). */
  cgFromNose_m: number
  /** Static margin in calibers. Positive = stable. */
  staticMargin_cal: number
}

/**
 * Aggregate marker payload — both loadings plus the visual constants the
 * 3D component needs (length for sanity assertions, body radius for
 * arrow offset).
 */
export interface CpCgMarkers {
  /** Full propellant — typical worst case for tactical missiles (CG aft). */
  full: CpCgPair
  /** Burnout (dry) — typical worst case for amateur HPR (CG forward, SM grows). */
  dry: CpCgPair
  /**
   * Whichever of {full, dry} has the SMALLEST static margin. This is the
   * pair the badge colour tracks because the vehicle has to be stable in
   * BOTH states (worst-case binding rule).
   */
  worst: CpCgPair
  /** Total nose-to-tail length (metres). */
  refLength_m: number
  /** Body radius (metres) — arrows offset this far from the rocket axis. */
  bodyRadius_m: number
  /** Stability bucket of the worst-case pair. */
  classification: StabilityClass
  /** True iff `full` was the worst case (drives the small "wet/dry" badge). */
  worstIsFull: boolean
}

export interface UseCpCgMarkersOptions {
  /**
   * Allowable absolute tolerance (metres) when sanity-checking that the
   * CP/CG fit inside the nose-tip → tail span. Out-of-range
   * results collapse to `null`. Defaults to 0.5 m so a 2 m rocket with
   * a slightly-too-far-forward CG (e.g. 2.25 m from nose because the
   * operator typed `length_m=2` but `xcg_full_m=2.25`) still renders;
   * obviously-broken inputs (> 0.5 m beyond the tail) are dropped to
   * avoid misleading the operator.
   */
  outOfRangeTolerance_m?: number
}

// ──────────────────────────────────────────────────────────────────────────
// Internal helpers
// ──────────────────────────────────────────────────────────────────────────

const DEFAULT_OUT_OF_RANGE_TOL_M = 0.5

/**
 * Classify a static-margin value (in calibers) into the visual band the
 * Page 1.9 Review card already uses. Pure function so the unit test can
 * sweep the full range without spinning up a composable.
 *
 * NaN / non-finite ⇒ 'unknown' — never 'unstable' (Rule #12 fail-loud:
 * the operator needs to see "awaiting inputs" instead of a false alarm).
 */
export function classifyStaticMargin_cal(
  value_cal: number | null | undefined,
): StabilityClass {
  return classifyStaticMarginBand(value_cal)
}

/**
 * Convert one resolved stability result into a CpCgPair in world-space.
 *
 * Returns `null` when:
 *   - The result itself is null / undefined (WASM not ready, spec invalid).
 *   - Either x_cp or x_cg is non-finite (NaN propagation guard).
 *   - The CP or CG falls more than `tolerance_m` outside the
 *     `[0, refLength_m]` span — usually a sign the operator's draft is
 *     half-authored (e.g. body length 0 while xcg_full_m = 1.5).
 */
function pairFromStaticStability(
  result: StaticMarginResult | null,
  refLength_m: number,
  tolerance_m: number,
): CpCgPair | null {
  if (!result) return null
  const cpFromNose_m = result.x_cp_m_from_nose
  const cgFromNose_m = result.x_cg_m_from_nose
  const sm_cal = result.static_margin_calibers
  if (
    !Number.isFinite(cpFromNose_m) ||
    !Number.isFinite(cgFromNose_m) ||
    !Number.isFinite(sm_cal)
  ) {
    return null
  }
  // Out-of-range guard: half-authored drafts can put x_cg beyond the
  // tail. We want to surface "still loading" rather than parade an
  // arrow that floats in empty space below the rocket.
  const halfLen_m = refLength_m / 2
  const span_min = -tolerance_m
  const span_max = refLength_m + tolerance_m
  if (
    cpFromNose_m < span_min ||
    cpFromNose_m > span_max ||
    cgFromNose_m < span_min ||
    cgFromNose_m > span_max
  ) {
    return null
  }
  return {
    cpWorldY_m: halfLen_m - cpFromNose_m,
    cgWorldY_m: halfLen_m - cgFromNose_m,
    cpFromNose_m,
    cgFromNose_m,
    staticMargin_cal: sm_cal,
  }
}

// ──────────────────────────────────────────────────────────────────────────
// Composable
// ──────────────────────────────────────────────────────────────────────────

/**
 * Reactive composable returning ready-to-render CP/CG markers.
 *
 * The composable does NOT trigger WASM calls itself — it consumes refs
 * that some upstream `useDesignFeedback()` already populates (typically
 * `VehicleWizardLayout.vue` which mounts the feedback composable once
 * and shares it with the constraint badges + this marker pipeline,
 * keeping the WASM evaluator off the duplicate-work path).
 *
 * Returns `null` until BOTH `staticMarginFull` and `staticMarginDry`
 * are populated — partial markers are confusing more than they help.
 *
 * @req SR-DSN-CPCG-MARKER-001
 */
export function useCpCgMarkers(
  designSpec: Ref<DesignSpec | null>,
  staticMarginFull: Ref<StaticMarginResult | null>,
  staticMarginDry: Ref<StaticMarginResult | null>,
  options: UseCpCgMarkersOptions = {},
): { markers: ComputedRef<CpCgMarkers | null> } {
  const tolerance_m =
    options.outOfRangeTolerance_m ?? DEFAULT_OUT_OF_RANGE_TOL_M

  const markers = computed<CpCgMarkers | null>(() => {
    const spec = designSpec.value
    if (!spec) return null

    const refLength_m = spec.nose.length_m + spec.body.length_m
    const bodyRadius_m = spec.body.diameter_m / 2
    if (!Number.isFinite(refLength_m) || refLength_m <= 0) return null
    if (!Number.isFinite(bodyRadius_m) || bodyRadius_m <= 0) return null

    const full = pairFromStaticStability(
      staticMarginFull.value,
      refLength_m,
      tolerance_m,
    )
    const dry = pairFromStaticStability(
      staticMarginDry.value,
      refLength_m,
      tolerance_m,
    )
    if (!full || !dry) return null

    // Worst-case = smallest static margin (tightest stability). Shared with
    // the Page 1.9 review card via `worstCaseLoadingIsFull` so the 3D overlay
    // and the card can never disagree on which loading binds (Rule #31 + #23).
    // Both margins are finite here (`pairFromStaticStability` dropped non-finite
    // results above), so the `?? true` only narrows `boolean | null` to
    // `boolean` — it is structurally unreachable.
    const worstIsFull =
      worstCaseLoadingIsFull(full.staticMargin_cal, dry.staticMargin_cal) ??
      true
    const worst = worstIsFull ? full : dry

    return {
      full,
      dry,
      worst,
      refLength_m,
      bodyRadius_m,
      classification: classifyStaticMargin_cal(worst.staticMargin_cal),
      worstIsFull,
    }
  })

  return { markers }
}
