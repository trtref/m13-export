/**
 * Pure TS geodesy helpers for the Cesium globe overlays.
 *
 * The Cesium runtime is heavy (~5 MB), so we keep the small math
 * primitives here — fully testable in Node without spinning up the
 * WebGL view. The viewer-side code (`CesiumViewer.vue`,
 * `MissionMap.vue`) consumes these helpers and converts results to
 * `Cesium.Cartesian3` lazily.
 *
 * Conventions:
 *   * Inputs in radians unless `_deg` suffix.
 *   * Spherical-earth model (R = 6371 km) — bit-exact parity with
 *     `core_cpp/src/mission/lambert_ballistic.cpp`.
 *   * NED tangent-plane offsets are (north_m, east_m, down_m).
 */

export const EARTH_R_M = 6_371_000
export const D2R = Math.PI / 180
export const R2D = 180 / Math.PI

// ---------------------------------------------------------------------------
// Geodesic primitives — match `mission::great_circle_range_m` etc.
// ---------------------------------------------------------------------------

/** Great-circle distance (m) between two LLA points (radians). */
export function greatCircleRangeM(
  lat1: number,
  lon1: number,
  lat2: number,
  lon2: number,
): number {
  const dLat = lat2 - lat1
  const dLon = lon2 - lon1
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(lat1) * Math.cos(lat2) * Math.sin(dLon / 2) ** 2
  return 2 * EARTH_R_M * Math.asin(Math.min(1, Math.sqrt(a)))
}

/** Initial bearing (rad, 0 = north) from p1 to p2. */
export function initialBearingRad(
  lat1: number,
  lon1: number,
  lat2: number,
  lon2: number,
): number {
  const dLon = lon2 - lon1
  const y = Math.sin(dLon) * Math.cos(lat2)
  const x =
    Math.cos(lat1) * Math.sin(lat2) -
    Math.sin(lat1) * Math.cos(lat2) * Math.cos(dLon)
  const b = Math.atan2(y, x)
  return (b + 2 * Math.PI) % (2 * Math.PI)
}

/**
 * Forward geodesic — destination LLA given start, bearing (rad), range (m).
 * Mirrors the C++ `destination()` helper inside `footprint_envelope.cpp`.
 */
export function destinationLla(
  lat1: number,
  lon1: number,
  bearing: number,
  rangeM: number,
): { lat: number; lon: number } {
  const dr = rangeM / EARTH_R_M
  const sl1 = Math.sin(lat1)
  const cl1 = Math.cos(lat1)
  const sd = Math.sin(dr)
  const cd = Math.cos(dr)
  const sb = Math.sin(bearing)
  const cb = Math.cos(bearing)
  const lat2 = Math.asin(sl1 * cd + cl1 * sd * cb)
  const lon2 = lon1 + Math.atan2(sb * sd * cl1, cd - sl1 * Math.sin(lat2))
  return { lat: lat2, lon: lon2 }
}

// ---------------------------------------------------------------------------
// Cartesian helpers (NED ↔ LLA on a tangent plane around an anchor)
// ---------------------------------------------------------------------------

/**
 * NED (north_m, east_m, down_m) → LLA, anchored at a launch site.
 * Equirectangular projection — good for ranges < ~500 km. Beyond that
 * use `destinationLla` with a bearing.
 */
export function nedToLla(
  ned: readonly [number, number, number],
  anchorLat: number,
  anchorLon: number,
  anchorAlt: number,
): { lat: number; lon: number; alt: number } {
  const [n, e, d] = ned
  const lat = anchorLat + n / EARTH_R_M
  const lon =
    anchorLon + e / (EARTH_R_M * Math.max(Math.cos(anchorLat), 1e-9))
  const alt = anchorAlt - d
  return { lat, lon, alt }
}

/** Convenience: LLA → flat NED relative to an anchor. */
export function llaToNed(
  lat: number,
  lon: number,
  alt: number,
  anchorLat: number,
  anchorLon: number,
  anchorAlt: number,
): [number, number, number] {
  const n = (lat - anchorLat) * EARTH_R_M
  const e = (lon - anchorLon) * EARTH_R_M * Math.cos(anchorLat)
  const d = anchorAlt - alt
  return [n, e, d]
}

// ---------------------------------------------------------------------------
// Trajectory polyline sampler — for the fan-of-three preview
// ---------------------------------------------------------------------------

/**
 * Sample the great-circle coordinate track between launch and impact.
 * Altitude is linearly interpolated between the two endpoint altitudes so
 * Cesium draws the visible path beside the coordinate markers instead of at
 * sea level.
 *
 * Returns a flat `[lon°, lat°, alt_m, lon°, lat°, alt_m, ...]` array.
 */
export function sampleGreatCircleTrack(
  launchLatRad: number,
  launchLonRad: number,
  impactLatRad: number,
  impactLonRad: number,
  nSamples = 64,
  launchAltM = 0,
  impactAltM = 0,
): number[] {
  const total = greatCircleRangeM(
    launchLatRad,
    launchLonRad,
    impactLatRad,
    impactLonRad,
  )
  const bearing = initialBearingRad(
    launchLatRad,
    launchLonRad,
    impactLatRad,
    impactLonRad,
  )
  const out: number[] = []
  for (let i = 0; i <= nSamples; i++) {
    const t = i / nSamples
    const { lat, lon } = destinationLla(
      launchLatRad,
      launchLonRad,
      bearing,
      t * total,
    )
    const alt = launchAltM + (impactAltM - launchAltM) * t
    out.push(lon * R2D, lat * R2D, alt)
  }
  return out
}

/**
 * Sample a parabolic ballistic arc between launch and impact with endpoint
 * altitudes preserved. `apogeeM` is the visual lift above the linearly
 * interpolated launch→impact altitude baseline. Pure approximation — useful
 * for a quick visual preview before the full numerical trajectory is
 * available.
 *
 * Returns a flat `[lon°, lat°, alt_m, lon°, lat°, alt_m, ...]` array.
 */
export function sampleBallisticArc(
  launchLatRad: number,
  launchLonRad: number,
  impactLatRad: number,
  impactLonRad: number,
  apogeeM: number,
  nSamples = 64,
  launchAltM = 0,
  impactAltM = 0,
): number[] {
  const total = greatCircleRangeM(
    launchLatRad,
    launchLonRad,
    impactLatRad,
    impactLonRad,
  )
  const bearing = initialBearingRad(
    launchLatRad,
    launchLonRad,
    impactLatRad,
    impactLonRad,
  )
  const out: number[] = []
  for (let i = 0; i <= nSamples; i++) {
    const t = i / nSamples           // ∈ [0, 1]
    const r = t * total
    const { lat, lon } = destinationLla(
      launchLatRad,
      launchLonRad,
      bearing,
      r,
    )
    // Parabolic profile: alt = 4 · h_apo · t · (1 - t)
    const baselineAlt = launchAltM + (impactAltM - launchAltM) * t
    const alt = baselineAlt + 4 * apogeeM * t * (1 - t)
    out.push(lon * R2D, lat * R2D, alt)
  }
  return out
}
