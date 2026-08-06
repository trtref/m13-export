/**
 * Vitest unit tests for `lib/cesium-projection.ts`.
 *
 * These helpers are the parity baseline between the Vue UI and the C++
 * `mission::lambert_ballistic` geodesy primitives — a regression here
 * means the on-screen footprint won't line up with the solver.
 */
import { describe, expect, it } from 'vitest'

import {
  destinationLla,
  EARTH_R_M,
  greatCircleRangeM,
  initialBearingRad,
  llaToNed,
  nedToLla,
  sampleBallisticArc,
  sampleGreatCircleTrack,
  R2D,
} from '../cesium-projection'

const D2R = Math.PI / 180

// ---------------------------------------------------------------------------
// greatCircleRangeM
// ---------------------------------------------------------------------------

describe('greatCircleRangeM', () => {
  it('returns 0 for identical points', () => {
    expect(greatCircleRangeM(0, 0, 0, 0)).toBe(0)
  })

  it('matches the spherical-earth analytic for 1° equator', () => {
    const d = greatCircleRangeM(0, 0, 0, D2R * 1)
    // 1° on sphere = π·R/180
    expect(d).toBeCloseTo((Math.PI * EARTH_R_M) / 180, 0)
  })

  it('is symmetric', () => {
    const a = greatCircleRangeM(0.1, 0.2, 0.3, 0.4)
    const b = greatCircleRangeM(0.3, 0.4, 0.1, 0.2)
    expect(a).toBeCloseTo(b, 6)
  })

  it('pins the M397 HL2T16 map path shown to the operator', () => {
    const launchLat = 18.09999967 * D2R
    const launchLon = 45.04999967 * D2R
    const targetLat = 18.95959467907327 * D2R
    const targetLon = 47.240160774896964 * D2R

    expect(
      greatCircleRangeM(launchLat, launchLon, targetLat, targetLon),
    ).toBeCloseTo(249_906.548208, 3)
    expect(
      initialBearingRad(launchLat, launchLon, targetLat, targetLon) * R2D,
    ).toBeCloseTo(67.167997448, 6)
  })
})

// ---------------------------------------------------------------------------
// initialBearingRad
// ---------------------------------------------------------------------------

describe('initialBearingRad', () => {
  it('north points to bearing 0', () => {
    const b = initialBearingRad(0, 0, D2R * 1, 0)
    expect(b).toBeCloseTo(0, 6)
  })

  it('east points to bearing π/2', () => {
    const b = initialBearingRad(0, 0, 0, D2R * 1)
    expect(b).toBeCloseTo(Math.PI / 2, 6)
  })

  it('south points to bearing π', () => {
    const b = initialBearingRad(D2R * 1, 0, -D2R * 1, 0)
    expect(b).toBeCloseTo(Math.PI, 6)
  })
})

// ---------------------------------------------------------------------------
// destinationLla — round-trip with greatCircleRangeM
// ---------------------------------------------------------------------------

describe('destinationLla', () => {
  it('round-trips for a 100 km eastbound shot', () => {
    const start = { lat: 33 * D2R, lon: 35 * D2R }
    const dest = destinationLla(start.lat, start.lon, Math.PI / 2, 100_000)
    const back = greatCircleRangeM(start.lat, start.lon, dest.lat, dest.lon)
    expect(back).toBeCloseTo(100_000, 0)
  })

  it('returns the start point for zero range', () => {
    const dest = destinationLla(0.5, 0.6, 1.0, 0)
    expect(dest.lat).toBeCloseTo(0.5, 12)
    expect(dest.lon).toBeCloseTo(0.6, 12)
  })
})

// ---------------------------------------------------------------------------
// NED ↔ LLA
// ---------------------------------------------------------------------------

describe('NED ↔ LLA round-trip', () => {
  it('llaToNed → nedToLla recovers original (small offset)', () => {
    const anchor = { lat: 33 * D2R, lon: 35 * D2R, alt: 100 }
    const target = { lat: 33.001 * D2R, lon: 35.001 * D2R, alt: 200 }
    const ned = llaToNed(target.lat, target.lon, target.alt,
                            anchor.lat, anchor.lon, anchor.alt)
    const back = nedToLla(ned, anchor.lat, anchor.lon, anchor.alt)
    expect(back.lat).toBeCloseTo(target.lat, 9)
    expect(back.lon).toBeCloseTo(target.lon, 9)
    expect(back.alt).toBeCloseTo(target.alt, 6)
  })
})

// ---------------------------------------------------------------------------
// sampleGreatCircleTrack
// ---------------------------------------------------------------------------

describe('sampleGreatCircleTrack', () => {
  it('preserves endpoint coordinates and interpolates endpoint altitudes', () => {
    const arr = sampleGreatCircleTrack(0, 0, 0.001, 0, 4, 120, 320)
    expect(arr[0]).toBeCloseTo(0, 6)
    expect(arr[1]).toBeCloseTo(0, 6)
    expect(arr[2]).toBe(120)

    const last = arr.length
    expect(arr[last - 3]).toBeCloseTo(0, 6)
    expect(arr[last - 2]).toBeCloseTo(0.001 * R2D, 6)
    expect(arr[last - 1]).toBe(320)

    const midpointAlt = arr[2 * 3 + 2]
    expect(midpointAlt).toBeCloseTo(220, 6)
  })
})

// ---------------------------------------------------------------------------
// sampleBallisticArc
// ---------------------------------------------------------------------------

describe('sampleBallisticArc', () => {
  it('starts at launch and ends at impact', () => {
    const arr = sampleBallisticArc(0, 0, 0.001, 0, 1000, 16)
    expect(arr[0]).toBeCloseTo(0, 6)
    expect(arr[1]).toBeCloseTo(0, 6)
    expect(arr[2]).toBe(0)
    // Last sample at (lon=0, lat=0.001 rad, alt=0)
    const last = arr.length
    expect(arr[last - 3]).toBeCloseTo(0, 6)
    expect(arr[last - 2]).toBeCloseTo(0.001 * R2D, 6)
    expect(arr[last - 1]).toBe(0)
  })

  it('keeps launch and impact altitudes instead of forcing sea-level endpoints', () => {
    const arr = sampleBallisticArc(0, 0, 0.001, 0, 1000, 16, 2250, 2310)
    expect(arr[2]).toBe(2250)
    const last = arr.length
    expect(arr[last - 1]).toBe(2310)
  })

  it('peak altitude near apogee occurs at midpoint', () => {
    const apo = 50_000
    const N = 100
    const arr = sampleBallisticArc(0, 0, 0.001, 0, apo, N)
    // Midpoint index has largest altitude.
    let peakIdx = 0
    let peakAlt = 0
    for (let i = 0; i < N + 1; i++) {
      const alt = arr[i * 3 + 2]
      if (alt > peakAlt) {
        peakAlt = alt
        peakIdx = i
      }
    }
    expect(Math.abs(peakIdx - N / 2)).toBeLessThanOrEqual(1)
    expect(peakAlt).toBeCloseTo(apo, 0)
  })
})
