import { describe, expect, it } from 'vitest'

import { resolveLaunchAzimuth } from '@/lib/launchAzimuth'
import type { LaunchSetupSpec, TargetSpec } from '@/types/simulationScenario'

const setup = (mode: 'target' | 'manual', azimuth_deg = 271): LaunchSetupSpec => ({
  elevation_deg: 60,
  azimuth_mode: mode,
  azimuth_deg,
  window_start: null,
  window_end: null,
})
const site = { country: null, siteName: 'Origin', lat_deg: 0, lon_deg: 0, alt_m: 0 }
const stationary = (lat_deg: number, lon_deg: number) =>
  ({ type: 'stationary', lat_deg, lon_deg, alt_m: 0, radius_m: 10, altitudeMode: 'absolute' }) as TargetSpec

describe('resolveLaunchAzimuth', () => {
  it.each([
    [1, 0, 0],
    [0, 1, 90],
    [-1, 0, 180],
    [0, -1, 270],
  ])('derives cardinal bearing to (%s,%s)', (lat, lon, expected) => {
    expect(resolveLaunchAzimuth(setup('target'), site, stationary(lat, lon)).azimuthDeg)
      .toBeCloseTo(expected, 8)
  })

  it('takes the short direction across the antimeridian', () => {
    const result = resolveLaunchAzimuth(
      setup('target'),
      { ...site, lon_deg: 179.9 },
      stationary(0, -179.9),
    )
    expect(result.azimuthDeg).toBeCloseTo(90, 5)
  })

  it('supports moving initial position and area canonical centre', () => {
    const moving = {
      type: 'moving', initial_lat_deg: 0, initial_lon_deg: 1, initial_alt_m: 0,
      speed_mps: 10, heading_deg: 0, maneuverability_g: 0, maneuver_g: 0,
      maneuver_dir: 'right', maneuver_kind: 'constant', maneuver_freq_rad_s: 0,
      altitudeMode: 'absolute',
    } as TargetSpec
    const area = {
      type: 'area', shape: 'circle', geometry: [1, 0, 100], centerAltM: 0,
      altitudeMode: 'absolute',
    } as TargetSpec
    expect(resolveLaunchAzimuth(setup('target'), site, moving).azimuthDeg).toBeCloseTo(90, 8)
    expect(resolveLaunchAzimuth(setup('target'), site, area).azimuthDeg).toBeCloseTo(0, 8)
  })

  it('returns explicit unavailable reasons instead of a stale manual scalar', () => {
    expect(resolveLaunchAzimuth(setup('target', 222), null, stationary(1, 0))).toMatchObject({
      available: false, azimuthDeg: null, reason: 'launch-site-missing',
    })
    expect(resolveLaunchAzimuth(setup('target', 222), site, null)).toMatchObject({
      available: false, azimuthDeg: null, reason: 'target-missing',
    })
    expect(resolveLaunchAzimuth(setup('target', 222), site, stationary(0, 0))).toMatchObject({
      available: false, azimuthDeg: null, reason: 'same-point',
    })
  })

  it('manual mode wraps and uses only the persisted scalar', () => {
    expect(resolveLaunchAzimuth(setup('manual', 450), null, null)).toMatchObject({
      available: true, azimuthDeg: 90, reason: null,
    })
  })
})
