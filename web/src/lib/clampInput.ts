// SPDX-License-Identifier: Apache-2.0
//
// J-R7.59.7 — Rule #15 root-cause generalisation of the Page 2.2 coordinate
// clamps (J-R7.59.3 clampLat/clampLon/clampAlt) to ANY numeric wizard input.
//
// Root cause the Page 2.2 re-inspection found: an `<input type="number">`'s
// `min`/`max` attributes are ADVISORY only — the browser uses them for the
// spinner + native-validation styling, but a TYPED out-of-range value still
// fires `@input` carrying that value. A handler that does
// `parseFloat(el.value) || 0` therefore lets e.g. `carrier_speed = 9999` reach
// the draft → `PATCH /api/simulationScenarios` (or `/api/runs`) returns 422, which
// `useSimulationScenarioStore.flush()` swallows as a server error — silently diverging the
// local draft from the server (Rule #13 / #36 at DAL D). J-R7.59.3 closed this
// for the 3 launch-site coordinate inputs with per-field `clampLat/Lon/Alt`,
// but the 16 air/ship sub-form inputs on the SAME page still used the bare
// `parseFloat(...) || 0` — the same root pattern, ungeneralised (Rule #15).
//
// This helper ENFORCES the input's own declared `min`/`max` in JS before the
// value enters the store, so the bound is single-sourced from the HTML
// attribute (which mirrors the Pydantic Field 1-to-1, Rule #14) and no
// out-of-range value can reach the wire. Reusable by every wizard numeric
// input; new inputs should prefer it. (The J-R7.59.3 `clampLat/Lon/Alt` are
// kept as-is because they are pinned by name + literal bound in
// `PHYSICAL_ENVELOPE::sim-launch-{altitude,latitude}`.)
//
// @req Rule #15 root-cause + Rule #23 reusability + Rule #32 envelope (UI)

/**
 * Clamp a number-input `@input` event's value to the input's own `min`/`max`
 * attributes.
 *
 * Contract (behaviour-preserving superset of the legacy `parseFloat(...) || 0`):
 *   - NaN (empty / partial typing) → 0 (matches the legacy default);
 *   - an in-range finite value → unchanged;
 *   - a value above `max` → `max`; below `min` → `min`;
 *   - a missing/blank/malformed `min` (or `max`) attribute leaves THAT side
 *     unbounded, so the helper is never TIGHTER than the markup declares (it
 *     degrades to a plain parse, never inventing a bound);
 *   - a null target → 0 (defensive).
 *
 * The bound therefore lives in exactly one place — the input's HTML `min`/`max`
 * — which the page already keeps equal to the server Pydantic Field bounds.
 */
export function clampEventToBounds(e: Event): number {
  const el = e.target as HTMLInputElement | null
  if (el === null) return 0
  const value = parseFloat(el.value)
  if (!Number.isFinite(value)) return 0
  const rawMin = el.min !== '' ? parseFloat(el.min) : Number.NEGATIVE_INFINITY
  const rawMax = el.max !== '' ? parseFloat(el.max) : Number.POSITIVE_INFINITY
  const lo = Number.isFinite(rawMin) ? rawMin : Number.NEGATIVE_INFINITY
  const hi = Number.isFinite(rawMax) ? rawMax : Number.POSITIVE_INFINITY
  return Math.min(hi, Math.max(lo, value))
}
