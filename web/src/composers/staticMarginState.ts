// SPDX-License-Identifier: Apache-2.0
//
// F4 closure (Rule #13 / #31) — honest "why is the static margin missing?"
// resolver for the Page 1.9 review card.
//
// Pre-fix the card mapped EVERY missing-result case to a single "unknown"
// status whose label was "Awaiting frame + mass inputs" with a permanent
// spinner. That conflated three very different situations:
//   * the operator has not defined a frame yet (genuinely awaiting input),
//   * the frame IS defined but the WASM design engine is still loading,
//   * the engine is loaded but returned no / a non-finite result for this
//     geometry — a real degraded state that should be surfaced, not hidden
//     behind a "give us more input" message (Rule #13 fail-loud).
//
// The screenshot symptom (F4): a Qabthah1 clone with a fully-defined frame
// showed "Awaiting frame + mass inputs", telling the operator to fix an
// input that was already present. This pure resolver lets the card name the
// real reason. Framework-free so the three branches are unit-tested without
// mounting the page.
//
// @req SR-UX-WIZARD-REVIEW-001 Rule #13 + Rule #31

export type SmPendingReason = 'no-frame' | 'computing' | 'unavailable'

/**
 * Shared design-time static-margin bands for every wizard surface that shows
 * the live Barrowman result.
 *
 * A positive static margin below one caliber is not statically unstable:
 * CP is still aft of CG, but the restoring margin is small. Calling that
 * state "vehicle will tumble" mixed a handling recommendation (nominal
 * design target >= 1 cal) with the physical sign boundary (SM < 0 cal).
 */
export type StaticMarginBand =
  | 'unstable'
  | 'marginal'
  | 'ok'
  | 'high'
  | 'over-stable'
  | 'unknown'

export interface StaticMarginPendingInput {
  /** True iff BOTH wet + dry static margins are present and finite. */
  hasResult: boolean
  /** True iff the draft carries a usable frame (length > 0, diameter > 0). */
  hasFrameGeometry: boolean
  /** True once the WASM design-feedback engine has finished loading. */
  engineReady: boolean
}

/**
 * Resolve WHY the static-margin result is missing, or `null` when it is
 * present (the caller should then render the numeric traffic-light).
 *
 * Precedence (most-specific actionable cause first):
 *   1. `no-frame`     — the operator must define geometry (Page 1.2).
 *   2. `computing`    — frame present, engine still loading; transient.
 *   3. `unavailable`  — frame present + engine ready but no / NaN result;
 *                       a real failure worth surfacing (degenerate
 *                       geometry, engine error) rather than a misleading
 *                       "awaiting input" message.
 */
export function resolveStaticMarginPending(
  input: StaticMarginPendingInput,
): SmPendingReason | null {
  if (input.hasResult) return null
  if (!input.hasFrameGeometry) return 'no-frame'
  if (!input.engineReady) return 'computing'
  return 'unavailable'
}

/**
 * Classify a finite static margin without changing its meaning:
 *   SM < 0       => statically unstable
 *   0 <= SM < 1  => positive but marginal restoring stability
 *   1..2.5       => nominal
 *   >2.5..4      => stable but control-heavy
 *   >4           => over-stable
 */
export function classifyStaticMarginBand(
  marginCal: number | null | undefined,
): StaticMarginBand {
  if (marginCal == null || !Number.isFinite(marginCal)) return 'unknown'
  if (marginCal < 0) return 'unstable'
  if (marginCal < 1) return 'marginal'
  if (marginCal <= 2.5) return 'ok'
  if (marginCal <= 4) return 'high'
  return 'over-stable'
}

/**
 * Keep near-neutral margins visible. Two decimals would render SAIER's
 * authoritative -0.004969 cal as "-0.00", hiding the physical sign that
 * determines the stability classification.
 */
export function formatStaticMarginCal(marginCal: number): string {
  if (!Number.isFinite(marginCal)) return '—'
  const decimals = marginCal !== 0 && Math.abs(marginCal) < 0.01 ? 3 : 2
  const formatted = marginCal.toFixed(decimals)
  return Number(formatted) === 0 ? (0).toFixed(decimals) : formatted
}

/**
 * F1 closure (Rule #31 + #23 + #15) — decide WHICH propellant loading binds
 * the static-margin verdict, so the Page 1.9 card and the 3D CP/CG overlay
 * agree on screen instead of one hardcoding the answer.
 *
 * The worst (binding) case is the SMALLEST static margin — the loading
 * closest to neutral stability. For a centre-tank design the CG migrates
 * aft as propellant burns, so burnout (dry) is tighter; but for a
 * forward-bias airframe (propellant aft of the dry CG, e.g. the Qabthah1
 * ATGM where full = 2.17 < dry = 2.39 cal) the FULL tank is tighter. The
 * card label must therefore be COMPUTED, not assume "burnout = worst" — the
 * root cause of the same-screen contradiction this closes: the 3D overlay
 * (`useCpCgMarkers`) already computed it, so the card statically labelling
 * the dry column "(worst case)" disagreed with the overlay on forward-bias
 * airframes.
 *
 * Returns:
 *   * `true`  — the full tank is the worst case (`full ≤ dry`).
 *   * `false` — dry / burnout is the worst case (`dry < full`).
 *   * `null`  — one or both margins are missing / non-finite; the caller
 *               must NOT mark either loading as "worst case".
 *
 * The tie-break (`full ≤ dry` ⇒ full) mirrors `useCpCgMarkers` exactly so
 * the two surfaces can never drift.
 */
export function worstCaseLoadingIsFull(
  fullMarginCal: number | null | undefined,
  dryMarginCal: number | null | undefined,
): boolean | null {
  if (
    fullMarginCal == null ||
    !Number.isFinite(fullMarginCal) ||
    dryMarginCal == null ||
    !Number.isFinite(dryMarginCal)
  ) {
    return null
  }
  return fullMarginCal <= dryMarginCal
}
