// SPDX-License-Identifier: Apache-2.0
// web/src/lib/targetQuickPick.ts
/**
 * J-MIS-TARGET-QUICK-PICK (2026-06-05) — Build target-coordinate
 * presets at canonical distances from the launch site, ordered by
 * the rocket's verified mission envelope.
 *
 * Founding instance: user request 2026-06-05 — "هنا لموقع الهدف
 * يطلب مني ادخل احداثيات اريد زر منسدل لاحداثيات جاهزة تبعد عن
 * احداثية الاطلاق المدخلة سابقا بمسافات 2 كم ، 3 كم 5 كم 50 كم
 * وهكذا حسب امكانية مدى الصاروخ المختار" (the target picker on
 * Page 2.5 only accepts raw lat/lon — give me a dropdown of ready
 * coordinates at 2/3/5/50 km from the launch site, scaled to the
 * selected rocket's range capability).
 *
 * ## Why a pure helper
 *
 * The math (start point + bearing + range → destination point) is
 * a closed-form sphere geodesic that already lives in
 * `@/lib/geo-projection.ts::destinationOnSphere` (Rule #23 — single
 * source of truth for every "great-circle destination" call in the
 * cockpit, including the Cesium impact ellipse renderer + the NED
 * spherical regime). This module wraps it with the JIHAD-specific
 * conventions:
 *
 *   * Distances are DERIVED from the rocket's `mission_envelope.
 *     max_range_m` (or the verified `recommended_mission.target.
 *     range_m` fallback) — Rule #37 input-derived physics. A 4 km
 *     ATGM never advertises a 50 km option (which would be silent
 *     out-of-envelope and would trigger the backend Rule #18
 *     warning under `strict_physics_check`).
 *
 *   * The bearing default is the operator's launch heading
 *     (`launchSetup.azimuth_deg`) so "5 km away" means "5 km along
 *     the direction you said you'd fire" — the natural cross-page
 *     handoff from Stage 2.3. Rule #41 (Launch attitude / heading
 *     ↔ target geometry) is registered in
 *     `docs/system/QUANTITY_HANDOFF.yaml::launch-site-to-target-
 *     quick-pick`.
 *
 *   * The label couples distance + cardinal + bearing so the
 *     operator never picks a coordinate without seeing where on
 *     the globe it lands (Rule #88 disclosure proximity — the
 *     bearing tag rides next to the distance, not in a banner).
 *
 *   * Pure function, deterministic (Rule #20). Same inputs → same
 *     ordered list every call. No fetches, no time, no RNG.
 *
 * ## What it does NOT do
 *
 * It does NOT validate that the destination is on land, off
 * water, or inside any range fence — those are operations-layer
 * concerns (Layer 8). The advisory range check on Page 2.5
 * (`exceedsReach` computed) already surfaces an out-of-envelope
 * warning when the picked coordinate exceeds the rocket's reach
 * (Rule #34 sandbox philosophy: nothing is blocked, the operator
 * sees the warning, the backend run gate is authoritative).
 *
 * @req SR-MIS-TARGET-001 Rule #15 Rule #20 Rule #23 Rule #25 Rule #37 Rule #41
 */
import { destinationOnSphere, type GeoOrigin } from '@/lib/geo-projection'

/**
 * One ready-to-apply preset. The wizard reads `lat_deg` + `lon_deg`
 * straight into the active target shape (stationary lat/lon, moving
 * initial lat/lon, or area-circle centre). The other fields are
 * informational — the `label` is what the operator sees in the
 * dropdown, the `distance_m` + `bearing_deg` let tests + the
 * tooltip surface the provenance.
 */
export interface QuickPickOption {
  /** Display label (e.g. "5 km · NE 045°" or "100 m · N 000°"). */
  label: string
  /** Great-circle range from the launch site, metres. */
  distance_m: number
  /** Bearing from launch (deg clockwise from true north). */
  bearing_deg: number
  /** Destination latitude (deg, north positive). */
  lat_deg: number
  /** Destination longitude (deg, east positive, wrapped to (-180, 180]). */
  lon_deg: number
}

/**
 * Canonical fraction-of-max-range steps. These ALWAYS appear in the
 * dropdown so a 4 km Qabthah1 shows 200 m / 400 m / 1 km / 2 km / 3
 * km / 4 km and a 42 km AIM-9 Lite shows 2.1 km / 4.3 km / 10.7 km
 * / 21.3 km / 32 km / 42.7 km. Together with `ROUND_KM_STEPS_M` they
 * give the operator a small in-envelope ladder regardless of how
 * big or small the rocket is. Rule #25 — named so a future tuning
 * decision is reviewable, not buried in a literal.
 */
export const CANONICAL_PERCENT_STEPS = [0.05, 0.1, 0.25, 0.5, 0.75, 1.0] as const

/**
 * Round-number quick steps in metres. ONLY those ≤ `maxRangeM` are
 * surfaced — a 4 km rocket never sees "50 km" (which would silently
 * trigger Rule #18 out-of-envelope). Mirrors the operator's mental
 * "2 km / 5 km / 10 km" intuition from the user request itself.
 */
export const ROUND_KM_STEPS_M = [
  1_000, 2_000, 3_000, 5_000, 10_000, 15_000, 20_000, 25_000, 30_000,
  50_000, 75_000, 100_000, 150_000, 200_000, 250_000, 500_000, 1_000_000,
] as const

/**
 * Convert a compass bearing (deg clockwise from true north) to the
 * canonical 8-point cardinal (N / NE / E / SE / S / SW / W / NW).
 * Wraps any input into [0, 360) first so a -90 ° bearing renders as
 * "W" not as garbage. Used by the label formatter so the operator
 * sees both the cardinal + the precise bearing.
 */
export function bearingToCardinal(bearingDeg: number): string {
  if (!Number.isFinite(bearingDeg)) return '—'
  const normalised = ((bearingDeg % 360) + 360) % 360
  if (normalised < 22.5 || normalised >= 337.5) return 'N'
  if (normalised < 67.5) return 'NE'
  if (normalised < 112.5) return 'E'
  if (normalised < 157.5) return 'SE'
  if (normalised < 202.5) return 'S'
  if (normalised < 247.5) return 'SW'
  if (normalised < 292.5) return 'W'
  return 'NW'
}

/**
 * Format a distance in metres into an operator-friendly string.
 *
 *   < 1 km    → "<N> m"            (e.g. "225 m")
 *   1-10 km   → "<X.X> km"         (e.g. "5.0 km")
 *   ≥ 10 km   → "<X> km"           (e.g. "42 km")
 *
 * The shoulder matches the Page 2.5 "Target ground range" line
 * which already uses km with 1 decimal place, so the dropdown
 * stays visually consistent with the existing range advisor.
 */
export function formatDistanceM(distanceM: number): string {
  if (!Number.isFinite(distanceM) || distanceM < 0) return '—'
  if (distanceM < 1000) return `${Math.round(distanceM)} m`
  if (distanceM < 10_000) return `${(distanceM / 1000).toFixed(1)} km`
  return `${Math.round(distanceM / 1000)} km`
}

/**
 * Build target quick-pick options for a launch site + rocket range.
 *
 * Returns `[]` (and the caller hides the dropdown) when:
 *   * `launchSite` is null / not yet authored on Page 2.2.
 *   * `maxRangeM` is null / 0 / not finite — every rocket we ship
 *     today has a `mission_envelope.max_range_m`, so this is the
 *     "legacy rocket without a derived envelope" defensive path
 *     (the caller can also fall back to the verified campaign
 *     range; this helper stays neutral and just accepts whichever
 *     positive scalar the caller picked).
 *
 * Otherwise returns a deduped + ascending list of options at:
 *
 *   * Every `ROUND_KM_STEPS_M` ≤ `maxRangeM` (e.g. 1 km, 2 km,
 *     5 km, … up to the rocket's range).
 *   * Every `CANONICAL_PERCENT_STEPS × maxRangeM` (e.g. 5 %, 10 %,
 *     25 %, 50 %, 75 %, 100 %).
 *
 * Dedup uses metre-precision (a 5 km option that coincides with
 * 100 % of a 5 km rocket appears once). Each option is computed
 * via `destinationOnSphere` so antimeridian + polar cases are
 * handled correctly (Rule #57 founding regime — same helper the
 * Cesium impact-ellipse renderer uses, no fresh great-circle math
 * here).
 *
 * The bearing defaults to 0° (due north) when the launch heading
 * is missing — that's the explicit Rule #41 fallback for an
 * unset establisher. The label still spells out the bearing so
 * the operator never picks a coordinate without knowing where it
 * lands.
 */
export function buildQuickPickOptions(
  launchSite: GeoOrigin | null,
  maxRangeM: number | null,
  bearingDeg: number | null,
): QuickPickOption[] {
  if (launchSite === null) return []
  if (
    !Number.isFinite(launchSite.lat)
    || !Number.isFinite(launchSite.lon)
  )
    return []
  if (maxRangeM === null || !Number.isFinite(maxRangeM) || maxRangeM <= 0)
    return []

  // Fallback to due north when the operator's heading is null /
  // unset / non-finite — Rule #41 default. The label still shows
  // the bearing so this defaulting is visible, not silent.
  const bearing =
    bearingDeg !== null && Number.isFinite(bearingDeg) ? bearingDeg : 0

  // Combine round-km steps (within range) with canonical % steps.
  // Use a Set keyed by integer metres so duplicates collapse into
  // a single ladder rung (Rule #20 deterministic ordering).
  const distancesM = new Set<number>()
  for (const stepM of ROUND_KM_STEPS_M) {
    if (stepM <= maxRangeM) distancesM.add(stepM)
  }
  for (const pct of CANONICAL_PERCENT_STEPS) {
    distancesM.add(Math.round(maxRangeM * pct))
  }

  const cardinal = bearingToCardinal(bearing)
  const bearingTag = `${cardinal} ${String(
    Math.round(((bearing % 360) + 360) % 360),
  ).padStart(3, '0')}°`

  const options: QuickPickOption[] = []
  const sorted = [...distancesM].sort((a, b) => a - b)
  for (const distance_m of sorted) {
    if (distance_m <= 0) continue
    const dest = destinationOnSphere(launchSite, distance_m, bearing)
    options.push({
      label: `${formatDistanceM(distance_m)} · ${bearingTag}`,
      distance_m,
      bearing_deg: bearing,
      lat_deg: dest.lat,
      lon_deg: dest.lon,
    })
  }
  return options
}
