// SPDX-License-Identifier: Apache-2.0
//
// J-R7.55 — Unit tests for `lib/missionTarget.ts` (geodetic mission target →
// launch-anchored NED `target_pose`). Closes the Rule #16 F12 gap found by the
// Page 2.1 deep inspection: the mission target authored in Stage 2.4/2.5 never
// reached the simulator's `target_pose`.
//
// The critical guard is the degrees→radians conversion: a 0.01° north offset
// must map to ~1112 m (Δlat·R), NOT ~63 710 m (the bug where degrees are fed
// straight into the radian-based `llaToNed`). Rule #25 unit discipline.
//
// @req SR-GUI-WIRE-001 Rule #14 Rule #16 Rule #20
import { describe, expect, it } from 'vitest'

import { missionTargetToPose } from '../missionTarget'
import type {
  AreaTargetSpec,
  LaunchSiteSpec,
  MovingTargetSpec,
  NoneTargetSpec,
  StationaryTargetSpec,
} from '@/types/simulationScenario'

const ANCHOR: LaunchSiteSpec = {
  country: null,
  siteName: 'pad',
  lat_deg: 33,
  lon_deg: 35,
  alt_m: 100,
}

// 0.01° of latitude at the launch anchor, in metres (Δlat·R).
const ONE_HUNDREDTH_DEG_NORTH_M = 0.01 * (Math.PI / 180) * 6_371_000 // ≈ 1111.95

describe('missionTargetToPose — null cases (Rule #13 no fabricated aim point)', () => {
  it('returns null when there is no target', () => {
    expect(missionTargetToPose(null, ANCHOR)).toBeNull()
  })

  it('returns null when there is no launch anchor', () => {
    const t: StationaryTargetSpec = {
      type: 'stationary', lat_deg: 33.01, lon_deg: 35, alt_m: 0,
      facility: '', radius_m: 5, cep_m: 5, tot_s: null,
    }
    expect(missionTargetToPose(t, null)).toBeNull()
  })

  it('returns null for a science / test sortie (none)', () => {
    const t: NoneTargetSpec = {
      type: 'none', testKind: 'full-envelope', measurementGoals: ['apogee'],
    }
    expect(missionTargetToPose(t, ANCHOR)).toBeNull()
  })

  it('returns null for an area target with no usable centre', () => {
    const t: AreaTargetSpec = { type: 'area', shape: 'polygon', geometry: [] }
    expect(missionTargetToPose(t, ANCHOR)).toBeNull()
  })
})

describe('missionTargetToPose — stationary', () => {
  it('converts geodetic lat/lon/alt to launch-anchored NED', () => {
    const t: StationaryTargetSpec = {
      type: 'stationary', lat_deg: 33.01, lon_deg: 35, alt_m: 200,
      facility: 'bridge', radius_m: 5, cep_m: 5, tot_s: null,
    }
    const pose = missionTargetToPose(t, ANCHOR)
    expect(pose).not.toBeNull()
    // North ≈ Δlat·R; the deg→rad guard (≈1112 m, not ≈63 710 m).
    expect(pose!.position_ned[0]).toBeCloseTo(ONE_HUNDREDTH_DEG_NORTH_M, 0)
    expect(pose!.position_ned[0]).toBeLessThan(2000) // catches the deg bug
    expect(pose!.position_ned[1]).toBeCloseTo(0, 3) // no east offset
    expect(pose!.position_ned[2]).toBeCloseTo(-100, 6) // anchorAlt(100) - alt(200)
    expect(pose!.velocity_ned).toEqual([0, 0, 0])
    expect(pose!.acceleration_ned).toEqual([0, 0, 0])
    expect(pose!.moving).toBe(false)
  })
})

// Standard gravity (must match missionTarget.ts G0_MPS2).
const G0_MPS2 = 9.80665

describe('missionTargetToPose — moving', () => {
  it('maps initial position + (speed, heading) → NED velocity, moving=true', () => {
    const t: MovingTargetSpec = {
      type: 'moving', vehicle: 'aircraft',
      initial_lat_deg: 33.02, initial_lon_deg: 35, initial_alt_m: 5000,
      speed_mps: 250, heading_deg: 90, maneuverability_g: 4,
      maneuver_g: 0, maneuver_dir: 'right',
      maneuver_kind: 'constant', maneuver_freq_rad_s: 0,
    }
    const pose = missionTargetToPose(t, ANCHOR)
    expect(pose).not.toBeNull()
    expect(pose!.position_ned[0]).toBeCloseTo(2 * ONE_HUNDREDTH_DEG_NORTH_M, 0)
    expect(pose!.position_ned[2]).toBeCloseTo(-4900, 6) // 100 - 5000
    // Heading 90° (due east) ⇒ velocity entirely on the E axis.
    expect(pose!.velocity_ned![0]).toBeCloseTo(0, 6)
    expect(pose!.velocity_ned![1]).toBeCloseTo(250, 6)
    expect(pose!.velocity_ned![2]).toBe(0)
    // maneuver_g = 0 ⇒ non-maneuvering: no commanded accel (Rule #36).
    expect(pose!.acceleration_ned).toEqual([0, 0, 0])
    expect(pose!.moving).toBe(true)
  })

  it('heading 0° points the velocity due north', () => {
    const t: MovingTargetSpec = {
      type: 'moving', vehicle: 'ground',
      initial_lat_deg: 33, initial_lon_deg: 35, initial_alt_m: 0,
      speed_mps: 30, heading_deg: 0, maneuverability_g: 1,
      maneuver_g: 0, maneuver_dir: 'right',
      maneuver_kind: 'constant', maneuver_freq_rad_s: 0,
    }
    const pose = missionTargetToPose(t, ANCHOR)!
    expect(pose.velocity_ned![0]).toBeCloseTo(30, 6)
    expect(pose.velocity_ned![1]).toBeCloseTo(0, 6)
  })
})

// Zarchan Ch.5 — the commanded target maneuver is the homing-loop disturbance.
// `missionTargetToPose` must map (maneuver_g, maneuver_dir, heading) onto a
// constant `acceleration_ned` ⊥ to the velocity. This is the reach the Ch.5
// inspection flagged as missing (Rule #16 / F12).
describe('missionTargetToPose — commanded maneuver (Zarchan Ch.5)', () => {
  const base = {
    type: 'moving' as const, vehicle: 'aircraft' as const,
    initial_lat_deg: 33.02, initial_lon_deg: 35, initial_alt_m: 5000,
    speed_mps: 250, maneuverability_g: 9,
    maneuver_kind: 'constant' as const, maneuver_freq_rad_s: 0,
  }

  it('right turn at heading 90° (east) accelerates due south (−north)', () => {
    const t: MovingTargetSpec = { ...base, heading_deg: 90, maneuver_g: 3, maneuver_dir: 'right' }
    const pose = missionTargetToPose(t, ANCHOR)!
    // right of east is south ⇒ a = [−3g, 0, 0].
    expect(pose.acceleration_ned![0]).toBeCloseTo(-3 * G0_MPS2, 4)
    expect(pose.acceleration_ned![1]).toBeCloseTo(0, 4)
    expect(pose.acceleration_ned![2]).toBe(0)
  })

  it('left turn flips the sign (north of east)', () => {
    const t: MovingTargetSpec = { ...base, heading_deg: 90, maneuver_g: 3, maneuver_dir: 'left' }
    const pose = missionTargetToPose(t, ANCHOR)!
    expect(pose.acceleration_ned![0]).toBeCloseTo(+3 * G0_MPS2, 4)
    expect(pose.acceleration_ned![1]).toBeCloseTo(0, 4)
  })

  it('right turn at heading 0° (north) accelerates due east', () => {
    const t: MovingTargetSpec = { ...base, heading_deg: 0, maneuver_g: 2, maneuver_dir: 'right' }
    const pose = missionTargetToPose(t, ANCHOR)!
    expect(pose.acceleration_ned![0]).toBeCloseTo(0, 4)
    expect(pose.acceleration_ned![1]).toBeCloseTo(+2 * G0_MPS2, 4)
  })

  it('the commanded accel is perpendicular to the velocity (turn, not boost)', () => {
    const t: MovingTargetSpec = { ...base, heading_deg: 37, maneuver_g: 5, maneuver_dir: 'right' }
    const pose = missionTargetToPose(t, ANCHOR)!
    const [vn, ve] = pose.velocity_ned!
    const [an, ae] = pose.acceleration_ned!
    // v · a ≈ 0 (no speed change) and |a| = maneuver_g·g0.
    expect(vn * an + ve * ae).toBeCloseTo(0, 2)
    expect(Math.hypot(an, ae)).toBeCloseTo(5 * G0_MPS2, 4)
  })

  it('maneuver_g = 0 ⇒ no commanded accel (bit-exact legacy, Rule #36)', () => {
    const t: MovingTargetSpec = { ...base, heading_deg: 123, maneuver_g: 0, maneuver_dir: 'left' }
    const pose = missionTargetToPose(t, ANCHOR)!
    expect(pose.acceleration_ned).toEqual([0, 0, 0])
  })
})

// Zarchan Ch.6 — the evasive profile (constant / barrel-roll / Vertical-S)
// reaches the run wire (J-R7.CH6.1). `acceleration_ned` is the amplitude; the
// kind + frequency shape it over time server-side in `target_state_at`.
describe('missionTargetToPose — Ch.6 evasive profile', () => {
  const base = {
    type: 'moving' as const, vehicle: 'aircraft' as const,
    initial_lat_deg: 33.02, initial_lon_deg: 35, initial_alt_m: 5000,
    speed_mps: 250, heading_deg: 90, maneuverability_g: 9, maneuver_dir: 'right' as const,
  }

  it('weave passes the kind + frequency through to the wire', () => {
    const t: MovingTargetSpec = { ...base, maneuver_g: 3, maneuver_kind: 'weave', maneuver_freq_rad_s: 1.5 }
    const pose = missionTargetToPose(t, ANCHOR)!
    expect(pose.maneuver_kind).toBe('weave')
    expect(pose.maneuver_freq_rad_s).toBe(1.5)
    // The amplitude vector is still the ⊥ maneuver accel (= max-g of the sweep).
    expect(Math.hypot(pose.acceleration_ned![0], pose.acceleration_ned![1]))
      .toBeCloseTo(3 * G0_MPS2, 4)
  })

  it('vertical_s passes through', () => {
    const t: MovingTargetSpec = { ...base, maneuver_g: 4, maneuver_kind: 'vertical_s', maneuver_freq_rad_s: 0.8 }
    const pose = missionTargetToPose(t, ANCHOR)!
    expect(pose.maneuver_kind).toBe('vertical_s')
    expect(pose.maneuver_freq_rad_s).toBe(0.8)
  })

  it('collapses to constant when maneuver_g = 0 (never fabricate a maneuver, Rule #36)', () => {
    const t: MovingTargetSpec = { ...base, maneuver_g: 0, maneuver_kind: 'weave', maneuver_freq_rad_s: 2 }
    const pose = missionTargetToPose(t, ANCHOR)!
    expect(pose.maneuver_kind).toBe('constant')
    expect(pose.maneuver_freq_rad_s).toBe(0)
    expect(pose.acceleration_ned).toEqual([0, 0, 0])
  })
})

describe('missionTargetToPose — area', () => {
  it('aims at the circle centre (geometry = [lat, lon, radius])', () => {
    const t: AreaTargetSpec = {
      type: 'area', shape: 'circle', geometry: [33.01, 35, 500],
    }
    const pose = missionTargetToPose(t, ANCHOR)!
    expect(pose.position_ned[0]).toBeCloseTo(ONE_HUNDREDTH_DEG_NORTH_M, 0)
    expect(pose.position_ned[2]).toBeCloseTo(100, 6) // ground (alt 0) − anchor 100
    expect(pose.moving).toBe(false)
  })

  it('aims at the polygon centroid (flat lat/lon pairs)', () => {
    const t: AreaTargetSpec = {
      type: 'area', shape: 'polygon',
      geometry: [33.0, 35.0, 33.02, 35.0], // centroid 33.01, 35
    }
    const pose = missionTargetToPose(t, ANCHOR)!
    expect(pose.position_ned[0]).toBeCloseTo(ONE_HUNDREDTH_DEG_NORTH_M, 0)
  })
})

describe('missionTargetToPose — determinism (Rule #20)', () => {
  it('is bit-identical across repeated calls', () => {
    const t: StationaryTargetSpec = {
      type: 'stationary', lat_deg: 33.5, lon_deg: 35.7, alt_m: 12,
      facility: '', radius_m: 5, cep_m: 5, tot_s: null,
    }
    expect(missionTargetToPose(t, ANCHOR)).toEqual(missionTargetToPose(t, ANCHOR))
  })
})
