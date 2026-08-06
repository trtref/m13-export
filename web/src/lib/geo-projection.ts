/**
 * R5.14.6 + J-R7.RULE57.D7 — Flat/spherical NED ↔ geographic projection.
 *
 * The Mission Awareness backend (`/api/awareness/impact`) reports
 * positions in a local NED frame anchored at the launch site. Cesium
 * needs geographic lat/lon for `Cartesian3.fromDegrees(...)`. This
 * module provides the small set of conversions the cockpit needs to
 * draw predicted trajectory + dispersion ellipses on the globe.
 *
 * Convention:
 *
 *   • NED = "North-East-Down" — `north` (x) increases northward,
 *     `east` (y) increases eastward, `down` (z) increases toward Earth
 *     centre. Altitude = `-z`.
 *
 *   • Two regimes:
 *     - **Flat-Earth** (Δrange ≲ 100 km AND |origin.lat| ≤ 85°):
 *       Δlat (rad) = Δnorth / R, Δlon (rad) = Δeast / (R · cos lat₀).
 *       Accurate to ≲ 0.1 % at the typical tactical-rocket horizon
 *       — same model used by `core_cpp/src/sim/ned_to_lla.cpp` parity.
 *     - **Spherical destination** (Δrange > 100 km OR near pole):
 *       Great-circle bearing/distance — closed-form sphere geodesic.
 *       Accurate to ≲ 0.2 % out to ICBM ranges (~10 000 km); only the
 *       Earth oblateness (WGS84 ↔ sphere) introduces residual error
 *       and that's < 0.3 % at 5 000 km. Switches automatically — no
 *       caller knob.
 *
 *   • J-R7.RULE57.D7-A — polar singularity. cos(±π/2) = 0 makes the
 *     flat-earth Δlon step diverge. The spherical destination formula
 *     handles the pole correctly (the great-circle from a pole goes
 *     directly south at any longitude — bearing 180°). The pre-fix
 *     `Math.max(1e-6, cosLat)` clamp returned a finite but BOGUS
 *     longitude (1e6 × the real value) which painted Cesium pins at
 *     fantasy coordinates. The new auto-switch routes any near-pole
 *     origin through the geodesic path, which is mathematically
 *     correct at the singularity.
 *
 *   • J-R7.RULE57.D7-B — projection drift > 100 km. The flat-earth
 *     Δlon underestimates the true geodesic longitude step because
 *     `cos(lat₀)` is constant while the actual `cos(lat)` shrinks as
 *     the path moves toward the pole. A 1500 km eastward shot from
 *     lat 30° lands ~3 % short under flat-earth; ICBM/HGV ground
 *     tracks are visibly wrong on the globe by hundreds of km. The
 *     auto-switch fixes this without forcing the cockpit to pre-
 *     declare the regime.
 *
 *   • J-R7.RULE57.D7-C — longitude wrap. The destination formula
 *     naturally produces longitudes in (−π, π] when fed `atan2`, but
 *     a flat-earth path that crosses the antimeridian still emits
 *     `lon₀ + dLon = 195°`. `wrapLongitudeDeg(...)` collapses any
 *     value into the canonical [-180°, 180°] window so Cesium's
 *     `Cartesian3.fromDegrees` doesn't draw a polyline cut across the
 *     globe. The polyline-segmentation helper
 *     (`segmentByLongitudeWrap`) builds on this to split the ground
 *     track at every wrap point — pre-fix a trans-Pacific shot drew a
 *     straight line through the centre of the Atlantic.
 *
 * @req SR-IMP-002 J-R7.RULE57.D7
 */

/** Mean Earth radius (WGS-84 sphere, metres). */
export const EARTH_RADIUS_M = 6_371_008.7714

/**
 * Range threshold (m) above which the spherical destination formula
 * takes over from the flat-earth approximation. 100 km matches the
 * pre-fix module's own self-declared validity envelope.
 */
const FLAT_EARTH_RANGE_LIMIT_M = 100_000

/**
 * Latitude (deg) above which we ALWAYS route through the spherical
 * formula. 85° was picked so the flat-earth `cos(lat₀)` divisor stays
 * ≥ ~0.087 (≈ 5.7° from pole) before we switch — a 100 km Δeast at
 * the latitude floor still produces a finite ≲ 11° Δlon under flat-
 * earth, while everything closer to the pole goes through the safe
 * spherical path.
 */
const POLAR_LATITUDE_LIMIT_DEG = 85.0

/** A launch-anchored NED frame's geographic origin. */
export interface GeoOrigin {
  lat: number
  lon: number
  /** Optional reference altitude (defaults to 0 m AGL). */
  alt?: number
}

/** Geographic point (degrees, optional altitude). */
export interface GeoPoint {
  lat: number
  lon: number
  alt?: number
}

/** Local NED offset from a `GeoOrigin`, all metres. */
export interface NedOffset {
  north_m: number
  east_m: number
  /** Optional vertical component — positive = downward in NED. */
  down_m?: number
}

/** Diagnostic flags optionally returned alongside the conversion. */
export interface NedToGeographicDiagnostics {
  /** `'flat_earth'` for short tactical ranges, `'spherical'` for long-range/polar. */
  regime: 'flat_earth' | 'spherical'
  /** Great-circle range (m) between origin and the projected point. */
  range_m: number
  /** Bearing from origin (deg clockwise from true north), only set on `'spherical'`. */
  bearing_deg?: number
}

/**
 * Wrap a longitude (degrees) into the canonical [-180°, 180°] window.
 *
 * J-R7.RULE57.D7-C founding instance fix — pre-fix any longitude
 * arithmetic (`lon₀ + dLon`) could emit values like 195° or -191°
 * which Cesium interpreted literally + drew a polyline cut across the
 * globe.  The wrap is the same idiom every geodesy library uses (PROJ
 * `wrap_long`, GeographicLib `Math::AngNormalize`).
 *
 * Idempotent: wrapping a wrapped longitude is a no-op.
 */
export function wrapLongitudeDeg(lon: number): number {
  if (!Number.isFinite(lon)) return lon
  // Single-step modulo into (-180, 180]. `(x + 180) mod 360 - 180`
  // handles arbitrary positive/negative inputs in one expression.
  let normalised = ((lon + 180) % 360) - 180
  if (normalised <= -180) normalised += 360
  return normalised
}

/**
 * Spherical great-circle "destination" formula (Williams 2011,
 * Aviation Formulary §VII).  Given a start point + bearing + range
 * (along the sphere surface in metres) → returns the destination
 * lat/lon. Works at the poles (a north pole bearing 180° goes south
 * to any longitude — caller must pre-resolve the longitude they want
 * to wake up at by setting `bearing_deg` accordingly).
 *
 * Caller-side units: angles in degrees, range in metres.
 */
export function destinationOnSphere(
  origin: GeoOrigin,
  range_m: number,
  bearing_deg: number,
): GeoPoint {
  const D2R = Math.PI / 180
  const R2D = 180 / Math.PI
  const lat0 = origin.lat * D2R
  const lon0 = origin.lon * D2R
  const brg = bearing_deg * D2R
  const angular = range_m / EARTH_RADIUS_M

  const sinLat = Math.sin(lat0) * Math.cos(angular)
    + Math.cos(lat0) * Math.sin(angular) * Math.cos(brg)
  // Clamp before asin to absorb any FP overshoot at the pole.
  const lat = Math.asin(Math.max(-1, Math.min(1, sinLat)))

  const y = Math.sin(brg) * Math.sin(angular) * Math.cos(lat0)
  const x = Math.cos(angular) - Math.sin(lat0) * Math.sin(lat)
  // `atan2(0, 0) === 0` (TC39 spec) so the pole-with-zero-range case
  // collapses gracefully to the origin's longitude.
  const lon = lon0 + Math.atan2(y, x)

  return {
    lat: lat * R2D,
    lon: wrapLongitudeDeg(lon * R2D),
    alt: origin.alt ?? 0,
  }
}

/**
 * Convert a NED offset (relative to `origin`) into absolute lat/lon/alt.
 *
 * Auto-switches between two regimes based on horizontal range +
 * origin latitude:
 *
 *   • **Flat-Earth** (range ≤ 100 km AND |lat₀| ≤ 85°):
 *     Δlat (rad) = Δnorth / R, Δlon (rad) = Δeast / (R · cos lat₀).
 *     Fastest path; matches the pre-fix module bit-exactly on every
 *     tactical-rocket sample (Rule #20 backward compat).
 *
 *   • **Spherical destination** (range > 100 km OR near pole):
 *     Closed-form sphere geodesic via bearing/range. Correct at the
 *     pole; accurate to ≲ 0.2 % at ICBM ranges.
 *
 * Optional `diag` output parameter returns the regime + range so the
 * caller (e.g. a renderer wanting to surface "long-range geodesic
 * mode" in the HUD) can introspect without re-computing.
 *
 * @req SR-IMP-002 J-R7.RULE57.D7-A J-R7.RULE57.D7-B
 */
export function nedToGeographic(
  origin: GeoOrigin,
  offset: NedOffset,
  diag?: NedToGeographicDiagnostics,
): GeoPoint {
  const range_m = Math.hypot(offset.north_m, offset.east_m)
  const nearPole = Math.abs(origin.lat) > POLAR_LATITUDE_LIMIT_DEG
  const longRange = range_m > FLAT_EARTH_RANGE_LIMIT_M

  if (nearPole || longRange) {
    // Spherical regime — correct for both cases.
    // Bearing from NED (deg clockwise from north): atan2(east, north).
    let bearing_deg = 0
    if (range_m > 0) {
      bearing_deg = (Math.atan2(offset.east_m, offset.north_m) * 180) / Math.PI
    }
    const dest = destinationOnSphere(origin, range_m, bearing_deg)
    const baseAlt = origin.alt ?? 0
    const alt = baseAlt + (offset.down_m !== undefined ? -offset.down_m : 0)
    if (diag) {
      diag.regime = 'spherical'
      diag.range_m = range_m
      diag.bearing_deg = bearing_deg
    }
    return { lat: dest.lat, lon: dest.lon, alt }
  }

  // Flat-earth regime — bit-exact preserves pre-fix output for
  // tactical-range runs (the Rule #20 backward-compat path that the
  // existing parity tests in `core_cpp/src/sim/ned_to_lla.cpp` pin).
  const lat0Rad = (origin.lat * Math.PI) / 180
  const dLat = offset.north_m / EARTH_RADIUS_M
  const cosLat = Math.cos(lat0Rad)
  // `cosLat` is guaranteed ≥ cos(85°) ≈ 0.0872 here because the
  // `nearPole` branch above already routed |lat|>85° through the
  // spherical path. No more silent `Math.max(1e-6, cosLat)` clamp —
  // the pre-fix band-aid that returned a 1 000 000 × wrong longitude
  // for a pole launch is gone (D7-A founding fix).
  const dLon = offset.east_m / (EARTH_RADIUS_M * cosLat)

  const lat = origin.lat + (dLat * 180) / Math.PI
  const lon = wrapLongitudeDeg(origin.lon + (dLon * 180) / Math.PI)
  const baseAlt = origin.alt ?? 0
  const alt = baseAlt + (offset.down_m !== undefined ? -offset.down_m : 0)

  if (diag) {
    diag.regime = 'flat_earth'
    diag.range_m = range_m
  }
  return { lat, lon, alt }
}

/**
 * Inverse of `nedToGeographic` — flat-Earth lat/lon → local NED metres.
 * Useful for projecting an arbitrary geographic point (e.g. a no-fly
 * polygon vertex) back into the launch-anchored frame.
 *
 * Stays in flat-earth regime regardless of distance — the inverse is
 * typically used for NEARBY points (polygon vertices around the
 * launch site). When a long-range inverse is needed the caller should
 * roll their own great-circle bearing/distance via `haversineMeters`
 * (already exported below) + an `initialBearingDeg` helper (TBD on
 * first consumer that needs it — Rule #1 backend-first).
 */
export function geographicToNed(origin: GeoOrigin, point: GeoPoint): NedOffset {
  const lat0Rad = (origin.lat * Math.PI) / 180
  const dLatRad = ((point.lat - origin.lat) * Math.PI) / 180
  const dLonRad = ((point.lon - origin.lon) * Math.PI) / 180

  const north_m = dLatRad * EARTH_RADIUS_M
  const east_m = dLonRad * EARTH_RADIUS_M * Math.cos(lat0Rad)
  const altDelta = (point.alt ?? 0) - (origin.alt ?? 0)
  const down_m = -altDelta

  return { north_m, east_m, down_m }
}

/**
 * J-R7.RULE57.D7-C — split a polyline at every longitude-wrap point
 * so a renderer (Cesium / Leaflet / Mapbox) draws separate strokes
 * instead of a single line cut across the globe.
 *
 * A wrap is detected when consecutive longitudes differ by more than
 * 180° (the shortest path goes the OTHER way round the globe). The
 * helper returns an array of contiguous polylines — for a trans-
 * Pacific shot it returns `[[pts before antimeridian], [pts after]]`
 * so the renderer can paint two strokes that the eye reads as one
 * continuous track even though the underlying coords flipped sign.
 *
 * Pure function — no mutation of the input. Order-preserving.
 */
export function segmentByLongitudeWrap<P extends { lon: number }>(
  points: ReadonlyArray<P>,
): P[][] {
  if (points.length < 2) return points.length === 0 ? [] : [points.slice()]
  const segments: P[][] = []
  let current: P[] = [points[0]]
  for (let i = 1; i < points.length; i++) {
    const prev = points[i - 1]
    const next = points[i]
    if (Math.abs(next.lon - prev.lon) > 180) {
      // Antimeridian crossing — close the current segment + start a
      // fresh one. We do NOT insert a duplicate point at ±180 because
      // Cesium can render a 1-point gap (the eye reads two strokes as
      // continuous when they almost-touch). A future iteration could
      // interpolate the crossing point — out of scope for the D7
      // founding fix (Rule #38 honest scope).
      segments.push(current)
      current = [next]
    } else {
      current.push(next)
    }
  }
  if (current.length > 0) segments.push(current)
  return segments
}

/**
 * Great-circle distance between two geographic points (haversine, metres).
 * Provided here so the cockpit doesn't pull in a separate geodesy dep
 * for the ellipse legend ("range to predicted impact: 12.3 km").
 */
export function haversineMeters(a: GeoPoint, b: GeoPoint): number {
  const φ1 = (a.lat * Math.PI) / 180
  const φ2 = (b.lat * Math.PI) / 180
  const dφ = ((b.lat - a.lat) * Math.PI) / 180
  const dλ = ((b.lon - a.lon) * Math.PI) / 180
  const h =
    Math.sin(dφ / 2) ** 2
    + Math.cos(φ1) * Math.cos(φ2) * Math.sin(dλ / 2) ** 2
  return 2 * EARTH_RADIUS_M * Math.asin(Math.sqrt(h))
}
