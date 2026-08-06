// SPDX-License-Identifier: Apache-2.0
//
// J-MIS.TARGET-PREVIEW.1 — Unit tests for `lib/missionTargetPreview.ts`
// (Stage 2 globe rail target VIEW computation). Covers the honesty matrix
// from the file header:
//
//   * targetType=null OR 'none'        → null (no marker)
//   * authored coords present          → authored variant, full fidelity
//   * no authored coords + launch site → schematic variant at default offset
//   * no authored coords + no anchor   → null (Rule #13 no fabricated coords)
//
// Plus the sub-kind differentiation that founded the helper (per the operator
// request: "if user picks moving, they see it visually — aircraft / ship /
// ground / missile too"): the schematic preview MUST emit a sub-kind so the
// downstream icon picker can render a different glyph per choice.
//
// @req Rule #13 Rule #20 Rule #34 Rule #36
import { describe, expect, it } from 'vitest'

import {
  SCHEMATIC_AREA_RADIUS_M,
  SCHEMATIC_DEFAULT_AREA_SHAPE,
  SCHEMATIC_DEFAULT_MOVING_VEHICLE,
  SCHEMATIC_MOVING_ALT_M,
  SCHEMATIC_RANGE_M,
  computeMissionTargetView,
} from '../missionTargetPreview'
import type {
  AreaTargetSpec,
  LaunchSetupSpec,
  LaunchSiteSpec,
  MovingTargetSpec,
  StationaryTargetSpec,
} from '@/types/simulationScenario'

// ── Fixtures ────────────────────────────────────────────────────────────────

const SANAA: LaunchSiteSpec = {
  country: 'YE',
  siteName: 'Sanaa',
  lat_deg: 15.3694,
  lon_deg: 44.191,
  alt_m: 2_250,
}

const NORTH_SETUP: LaunchSetupSpec = {
  elevation_deg: 35,
  azimuth_mode: "manual",
  azimuth_deg: 0, // due north
  window_start: null,
  window_end: null,
}

const EAST_SETUP: LaunchSetupSpec = {
  elevation_deg: 35,
  azimuth_mode: "manual",
  azimuth_deg: 90, // due east
  window_start: null,
  window_end: null,
}

// ── Honesty-matrix — null / 'none' / no-anchor paths ────────────────────────

describe('computeMissionTargetView — honesty matrix (Rule #13 + #36)', () => {
  it('returns null when targetType is null (operator has not picked yet)', () => {
    expect(
      computeMissionTargetView(null, null, SANAA, NORTH_SETUP),
    ).toBeNull()
  })

  it('returns null for targetType="none" (test flight, no marker)', () => {
    expect(
      computeMissionTargetView('none', null, SANAA, NORTH_SETUP),
    ).toBeNull()
  })

  it('returns null when no authored target AND no launch site (no anchor)', () => {
    // The Rule #13 guard: never fabricate a lat/lon out of thin air. The
    // operator's pick of "stationary" doesn't justify a marker on the map
    // when we have no launch site to anchor the preview against.
    expect(
      computeMissionTargetView('stationary', null, null, null),
    ).toBeNull()
    expect(
      computeMissionTargetView('moving', null, null, null),
    ).toBeNull()
    expect(
      computeMissionTargetView('area', null, null, null),
    ).toBeNull()
  })
})

// ── Authored — operator wrote real coords on Page 2.5 ───────────────────────

describe('computeMissionTargetView — authored (Page 2.5 coords entered)', () => {
  it('stationary with real coords → authored variant, kind=stationary', () => {
    const t: StationaryTargetSpec = {
      type: 'stationary',
      lat_deg: 15.5,
      lon_deg: 44.3,
      alt_m: 100,
      facility: 'bridge',
      radius_m: 50,
      cep_m: 30,
      tot_s: null,
    }
    const v = computeMissionTargetView('stationary', t, SANAA, NORTH_SETUP)!
    expect(v.variant).toBe('authored')
    expect(v.kind).toBe('stationary')
    expect(v.lat_deg).toBe(15.5)
    expect(v.lon_deg).toBe(44.3)
    expect(v.alt_m).toBe(100)
    expect(v.targetRadiusM).toBe(50)
    expect(v.cepM).toBe(30)
    // Stationary has no sub-kind (one icon family).
    expect(v.subKind).toBeUndefined()
  })

  it('suppresses zero/non-finite stationary ring values without fallbacks', () => {
    const t: StationaryTargetSpec = {
      type: 'stationary',
      lat_deg: 15.5,
      lon_deg: 44.3,
      alt_m: 100,
      facility: 'bridge',
      radius_m: 0,
      cep_m: Number.NaN,
      tot_s: null,
    }
    const v = computeMissionTargetView('stationary', t, SANAA, NORTH_SETUP)!
    expect(v.targetRadiusM).toBeUndefined()
    expect(v.cepM).toBeUndefined()
  })

  it('never propagates stationary radius/CEP fields to moving or schematic views', () => {
    const moving = computeMissionTargetView(
      'moving',
      {
        type: 'moving',
        vehicle: 'ground',
        initial_lat_deg: 15.5,
        initial_lon_deg: 44.3,
        initial_alt_m: 0,
        speed_mps: 10,
        heading_deg: 90,
        maneuverability_g: 1,
        maneuver_g: 0,
        maneuver_dir: 'right',
        maneuver_kind: 'constant',
        maneuver_freq_rad_s: 0,
      },
      SANAA,
      NORTH_SETUP,
    )!
    const schematic = computeMissionTargetView(
      'stationary',
      null,
      SANAA,
      NORTH_SETUP,
    )!
    expect(moving.targetRadiusM).toBeUndefined()
    expect(moving.cepM).toBeUndefined()
    expect(schematic.targetRadiusM).toBeUndefined()
    expect(schematic.cepM).toBeUndefined()
  })

  it.each<MovingTargetSpec['vehicle']>([
    'aircraft',
    'missile',
    'ground',
    'ship',
  ])(
    'moving (%s) with real coords → authored variant carries the vehicle sub-kind',
    (vehicle) => {
      const t: MovingTargetSpec = {
        type: 'moving',
        vehicle,
        initial_lat_deg: 15.55,
        initial_lon_deg: 44.25,
        initial_alt_m: 2_000,
        speed_mps: 200,
        heading_deg: 270,
        maneuverability_g: 4,
        maneuver_g: 0,
        maneuver_dir: 'right',
        maneuver_kind: 'constant',
        maneuver_freq_rad_s: 0,
      }
      const v = computeMissionTargetView('moving', t, SANAA, NORTH_SETUP)!
      expect(v.variant).toBe('authored')
      expect(v.kind).toBe('moving')
      // The sub-kind differentiation is the whole reason this rewrite exists —
      // each vehicle pick MUST reach the map so the icon can be picked per
      // type (aircraft chevron vs ship hull vs ground vehicle vs missile).
      expect(v.subKind).toBe(vehicle)
      expect(v.lat_deg).toBe(15.55)
      expect(v.lon_deg).toBe(44.25)
      expect(v.alt_m).toBe(2_000)
      expect(v.heading_deg).toBe(270)
      expect(v.speed_mps).toBe(200)
    },
  )

  it('area circle with [lat, lon, radius] geometry → authored variant + radius_m', () => {
    const t: AreaTargetSpec = {
      type: 'area',
      shape: 'circle',
      geometry: [15.5, 44.3, 1_500],
    }
    const v = computeMissionTargetView('area', t, SANAA, NORTH_SETUP)!
    expect(v.variant).toBe('authored')
    expect(v.kind).toBe('area')
    expect(v.subKind).toBe('circle')
    expect(v.lat_deg).toBe(15.5)
    expect(v.lon_deg).toBe(44.3)
    expect(v.radius_m).toBe(1_500)
  })

  it('area polygon with vertices → authored variant + polygon_deg passthrough', () => {
    const t: AreaTargetSpec = {
      type: 'area',
      shape: 'polygon',
      geometry: [15.5, 44.2, 15.6, 44.2, 15.55, 44.3],
    }
    const v = computeMissionTargetView('area', t, SANAA, NORTH_SETUP)!
    expect(v.variant).toBe('authored')
    expect(v.kind).toBe('area')
    expect(v.subKind).toBe('polygon')
    expect(v.polygon_deg).toEqual([15.5, 44.2, 15.6, 44.2, 15.55, 44.3])
  })

  it('area rectangle (same flat-list shape as polygon) carries subKind="rectangle"', () => {
    const t: AreaTargetSpec = {
      type: 'area',
      shape: 'rectangle',
      geometry: [15.5, 44.2, 15.6, 44.2, 15.6, 44.3, 15.5, 44.3],
    }
    const v = computeMissionTargetView('area', t, SANAA, NORTH_SETUP)!
    expect(v.subKind).toBe('rectangle')
  })

  it('area with empty geometry → schematic kicks in (NOT authored), shape hint preserved', () => {
    // Operator picked area + polygon on Page 2.5 but hasn't drawn vertices
    // yet. The authored path correctly refuses to fabricate a centre (Rule
    // #13 — no half-pair invention), but the schematic preview is exactly
    // the right fallback: place a "(preview)" marker at the default
    // downrange offset, carrying the polygon shape hint so the operator
    // sees WHICH area sub-kind they picked. Same pattern as stationary /
    // moving with (0,0,0) coords above.
    const t: AreaTargetSpec = { type: 'area', shape: 'polygon', geometry: [] }
    const v = computeMissionTargetView('area', t, SANAA, NORTH_SETUP)!
    expect(v.variant).toBe('schematic')
    expect(v.subKind).toBe('polygon')
    // The schematic doesn't carry a fabricated polygon outline — the
    // operator sees a placeholder circle at the schematic radius until
    // they author real vertices.
    expect(v.polygon_deg).toBeUndefined()
  })

  it('area with odd-length polygon geometry → schematic fallback (no half-pair fabrication)', () => {
    const t: AreaTargetSpec = {
      type: 'area',
      shape: 'polygon',
      geometry: [15.5, 44.2, 15.6], // dangling lat with no lon
    }
    const v = computeMissionTargetView('area', t, SANAA, NORTH_SETUP)!
    expect(v.variant).toBe('schematic')
    expect(v.subKind).toBe('polygon')
    expect(v.polygon_deg).toBeUndefined()
  })

  it('area with empty geometry + NO launch site → null (no anchor)', () => {
    // The Rule #13 hard line: the schematic fallback also needs a launch
    // anchor to place itself against. Empty geometry + no launch site =>
    // there is truly nowhere to put a marker.
    const t: AreaTargetSpec = { type: 'area', shape: 'polygon', geometry: [] }
    expect(computeMissionTargetView('area', t, null, null)).toBeNull()
  })

  it('stationary with all-zero coords ⇒ schematic kicks in (not authored)', () => {
    // The (0, 0, 0) coords are the `missionSpecToDraft` seed for "type
    // picked but coordinates not authored yet" — see that file's "Target
    // placement — honest limitation" header. The view MUST recognise this
    // as the schematic state, not an authored target at the equator on the
    // Atlantic.
    const t: StationaryTargetSpec = {
      type: 'stationary',
      lat_deg: 0,
      lon_deg: 0,
      alt_m: 0,
      facility: '',
      radius_m: 0,
      cep_m: 0,
      tot_s: null,
    }
    const v = computeMissionTargetView('stationary', t, SANAA, NORTH_SETUP)!
    expect(v.variant).toBe('schematic')
  })

  it('moving with all-zero coords ⇒ schematic kicks in (not authored)', () => {
    const t: MovingTargetSpec = {
      type: 'moving',
      vehicle: 'aircraft',
      initial_lat_deg: 0,
      initial_lon_deg: 0,
      initial_alt_m: 0,
      speed_mps: 0,
      heading_deg: 0,
      maneuverability_g: 0,
      maneuver_g: 0,
      maneuver_dir: 'right',
      maneuver_kind: 'constant',
      maneuver_freq_rad_s: 0,
    }
    const v = computeMissionTargetView('moving', t, SANAA, NORTH_SETUP)!
    expect(v.variant).toBe('schematic')
    // The sub-kind hint from the (otherwise empty) draft still reaches
    // the schematic — the operator's vehicle pick should preview even
    // before lat/lon are typed.
    expect(v.subKind).toBe('aircraft')
  })
})

// ── Schematic — type picked, coords not entered, launch site available ─────

describe('computeMissionTargetView — schematic (Page 2.4 type pick, no coords yet)', () => {
  it('stationary schematic anchors 30 km along the launch azimuth (north)', () => {
    const v = computeMissionTargetView('stationary', null, SANAA, NORTH_SETUP)!
    expect(v.variant).toBe('schematic')
    expect(v.kind).toBe('stationary')
    expect(v.alt_m).toBe(0) // ground target default
    // 30 km north of Sanaa: Δlat ≈ 30 000 / 6 371 000 rad ≈ 0.2697°
    expect(v.lat_deg).toBeGreaterThan(SANAA.lat_deg)
    expect(v.lat_deg - SANAA.lat_deg).toBeCloseTo(
      (SCHEMATIC_RANGE_M / 6_371_000) * (180 / Math.PI),
      3,
    )
    // Due north → no longitude change.
    expect(v.lon_deg).toBeCloseTo(SANAA.lon_deg, 5)
  })

  it('stationary schematic follows the azimuth (east → +lon, no +lat)', () => {
    const v = computeMissionTargetView('stationary', null, SANAA, EAST_SETUP)!
    expect(v.lon_deg).toBeGreaterThan(SANAA.lon_deg)
    // The latitude wobbles a touch on a great circle but stays near the
    // launch latitude at 30 km — the longitude change is the dominant effect.
    expect(Math.abs(v.lat_deg - SANAA.lat_deg)).toBeLessThan(0.01)
  })

  it('schematic falls back to due-north when no LaunchSetup is provided', () => {
    const v = computeMissionTargetView('stationary', null, SANAA, null)!
    expect(v.lat_deg).toBeGreaterThan(SANAA.lat_deg)
    expect(v.lon_deg).toBeCloseTo(SANAA.lon_deg, 5)
  })

  it('moving schematic defaults to "aircraft" when no sub-kind hint', () => {
    const v = computeMissionTargetView('moving', null, SANAA, NORTH_SETUP)!
    expect(v.variant).toBe('schematic')
    expect(v.kind).toBe('moving')
    expect(v.subKind).toBe(SCHEMATIC_DEFAULT_MOVING_VEHICLE)
    expect(v.subKind).toBe('aircraft')
    expect(v.alt_m).toBe(SCHEMATIC_MOVING_ALT_M.aircraft)
  })

  it.each<MovingTargetSpec['vehicle']>([
    'aircraft',
    'missile',
    'ground',
    'ship',
  ])(
    'moving schematic propagates sub-kind hint "%s" from the draft (Page 2.5 picked vehicle before coords)',
    (vehicle) => {
      // Operator has picked "moving" → vehicle on Page 2.5 but hasn't yet
      // typed lat/lon. The schematic preview MUST switch to that sub-kind's
      // icon immediately (the whole point of the founding request).
      const t: MovingTargetSpec = {
        type: 'moving',
        vehicle,
        initial_lat_deg: 0,
        initial_lon_deg: 0,
        initial_alt_m: 0,
        speed_mps: 0,
        heading_deg: 0,
        maneuverability_g: 0,
        maneuver_g: 0,
        maneuver_dir: 'right',
        maneuver_kind: 'constant',
        maneuver_freq_rad_s: 0,
      }
      const v = computeMissionTargetView('moving', t, SANAA, NORTH_SETUP)!
      expect(v.variant).toBe('schematic')
      expect(v.subKind).toBe(vehicle)
      // Each sub-kind's default altitude is distinct (aircraft 5 km,
      // missile 2 km, ship + ground 0 m) — the operator sees this on
      // the globe immediately on Page 2.5 even before typing coords.
      expect(v.alt_m).toBe(SCHEMATIC_MOVING_ALT_M[vehicle])
    },
  )

  it('moving schematic heading faces the launch site (incoming target)', () => {
    // North-azimuth launch → schematic target is north of the pad with
    // heading 180° (flying south, toward the launch site). This matches
    // the operator's "moving target" mental model = something coming AT
    // the missile.
    const v = computeMissionTargetView('moving', null, SANAA, NORTH_SETUP)!
    expect(v.heading_deg).toBe(180)
  })

  it('moving schematic heading flips with azimuth (east → 270°)', () => {
    const v = computeMissionTargetView('moving', null, SANAA, EAST_SETUP)!
    expect(v.heading_deg).toBe(270)
  })

  it('moving schematic emits speed=0 (never fabricate a speed — Rule #36)', () => {
    const v = computeMissionTargetView('moving', null, SANAA, NORTH_SETUP)!
    expect(v.speed_mps).toBe(0)
  })

  it('area schematic defaults to "circle" + a sensible radius', () => {
    const v = computeMissionTargetView('area', null, SANAA, NORTH_SETUP)!
    expect(v.variant).toBe('schematic')
    expect(v.kind).toBe('area')
    expect(v.subKind).toBe(SCHEMATIC_DEFAULT_AREA_SHAPE)
    expect(v.subKind).toBe('circle')
    expect(v.radius_m).toBe(SCHEMATIC_AREA_RADIUS_M)
  })

  it('area schematic propagates sub-kind hint when the draft picked a shape (Page 2.5)', () => {
    const t: AreaTargetSpec = {
      type: 'area',
      shape: 'polygon',
      geometry: [], // empty — operator picked shape but no vertices yet
    }
    // Empty geometry → authored path returns null (Rule #13) → schematic
    // takes over → carries the shape hint forward.
    const v = computeMissionTargetView('area', t, SANAA, NORTH_SETUP)!
    expect(v.variant).toBe('schematic')
    expect(v.subKind).toBe('polygon')
  })
})

// ── Determinism (Rule #20) ──────────────────────────────────────────────────

describe('computeMissionTargetView — Rule #20 determinism', () => {
  it('same inputs → byte-identical outputs across repeated calls', () => {
    const a = computeMissionTargetView('moving', null, SANAA, EAST_SETUP)
    const b = computeMissionTargetView('moving', null, SANAA, EAST_SETUP)
    expect(JSON.stringify(a)).toBe(JSON.stringify(b))
  })
})
