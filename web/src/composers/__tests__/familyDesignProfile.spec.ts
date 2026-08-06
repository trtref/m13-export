// SPDX-License-Identifier: Apache-2.0
//
// Vitest unit tests for `composers/familyDesignProfile.ts`.
//
// Locks in the J-R7.7.5.8 family-aware overrides:
//
//   * F4 — `getDefaultLaunchAngleDeg(family)` returns the correct
//     mission-regime angle (vertical 90°, high-angle 60°, mid-angle 45°,
//     horizontal 5°, glide 90° boost-phase).
//   * F5 — `getBadgeProfile(family)` returns exactly six BadgeSpecs and
//     the metric mix changes with the mission profile so a horizontal
//     ATGM never trips RED on Apogee or Max g.
//   * `deriveRangeM(apogee, angle)` matches the vacuum-trajectory
//     formula `4 × apogee / tan(θ)` and degrades safely at the
//     edges (θ ≤ 0°, θ ≥ 90°, apogee = 0).
//
// @req SR-UX-045 SR-DSN-FAMILY-PROFILE-001
import { describe, expect, it } from 'vitest'
import {
  getDefaultLaunchAngleDeg,
  getBadgeProfile,
  missionProfileFor,
  deriveRangeM,
  deriveTacticalRangeM,
  isTacticalProfile,
  type BadgeMetric,
} from '../familyDesignProfile'
import { CANONICAL_FAMILIES, type CanonicalFamily } from '@/types/vehicle_taxonomy.generated'

// ─────────────────────────────────────────────────────────────────────
// missionProfileFor + getDefaultLaunchAngleDeg — F4
// ─────────────────────────────────────────────────────────────────────

describe('missionProfileFor — every canonical family is mapped', () => {
  it('covers all 18 canonical families', () => {
    // Cardinal property: the registry MUST handle every family the
    // taxonomy can emit. If the codegen adds a new family the switch
    // below will throw and surface the gap in CI.
    for (const fam of CANONICAL_FAMILIES) {
      expect(() => missionProfileFor(fam)).not.toThrow()
      const p = missionProfileFor(fam)
      expect([
        'vertical',
        'high-angle',
        'mid-angle',
        'horizontal',
        'glide',
      ]).toContain(p)
    }
  })
})

describe('getDefaultLaunchAngleDeg — F4', () => {
  // sounding_rocket + launch_vehicle removed J-R7.7.5.23.
  it('returns 90° for tactical ballistic missiles', () => {
    expect(getDefaultLaunchAngleDeg('tactical_ballistic_missile')).toBe(90)
  })

  it('returns 90° for HGV boost phase', () => {
    expect(getDefaultLaunchAngleDeg('hypersonic_glide_vehicle')).toBe(90)
  })

  it('returns 60° for surface-to-air missiles', () => {
    expect(getDefaultLaunchAngleDeg('surface_to_air_atbm')).toBe(60)
    expect(getDefaultLaunchAngleDeg('surface_to_air_long_range')).toBe(60)
    expect(getDefaultLaunchAngleDeg('surface_to_air_multirole')).toBe(60)
    expect(getDefaultLaunchAngleDeg('manpads')).toBe(60)
  })

  it('returns 45° for artillery / single-stage tactical', () => {
    expect(getDefaultLaunchAngleDeg('artillery_rocket')).toBe(45)
    expect(getDefaultLaunchAngleDeg('single_stage_tactical')).toBe(45)
  })

  it('returns 5° for horizontal-launched families (ATGM, AAM, cruise, ASM)', () => {
    expect(getDefaultLaunchAngleDeg('anti_tank_atgm')).toBe(5)
    expect(getDefaultLaunchAngleDeg('air_to_ground_atgm')).toBe(5)
    expect(getDefaultLaunchAngleDeg('anti_ship_missile')).toBe(5)
    expect(getDefaultLaunchAngleDeg('anti_radiation_missile')).toBe(5)
    expect(getDefaultLaunchAngleDeg('cruise_missile')).toBe(5)
    expect(getDefaultLaunchAngleDeg('loitering_munition')).toBe(5)
    expect(getDefaultLaunchAngleDeg('air_to_air_short_range')).toBe(5)
    expect(getDefaultLaunchAngleDeg('air_to_air_medium_range')).toBe(5)
  })

  it('returns 90° (legacy default) when family is null', () => {
    expect(getDefaultLaunchAngleDeg(null)).toBe(90)
  })
})

// ─────────────────────────────────────────────────────────────────────
// getBadgeProfile — F5
// ─────────────────────────────────────────────────────────────────────

function metrics(family: CanonicalFamily | null): BadgeMetric[] {
  return getBadgeProfile(family).map((b) => b.metric)
}

describe('getBadgeProfile — F5', () => {
  it('always emits exactly six badges', () => {
    for (const fam of CANONICAL_FAMILIES) {
      expect(getBadgeProfile(fam).length).toBe(6)
    }
    expect(getBadgeProfile(null).length).toBe(6)
  })

  it('always includes the three universal badges', () => {
    // Static margin / T/W / Fineness are mission-regime-independent.
    for (const fam of CANONICAL_FAMILIES) {
      const m = metrics(fam)
      expect(m).toContain('static_margin')
      expect(m).toContain('tw_liftoff')
      expect(m).toContain('fineness')
    }
  })

  it('vertical profile mirrors the pre-J-R7.7.5.8 hardcoded set', () => {
    const m = metrics('tactical_ballistic_missile')
    expect(m).toEqual([
      'static_margin',
      'tw_liftoff',
      'fineness',
      'apogee',
      'max_q',
      'max_g',
    ])
  })

  it('horizontal profile shows Range + Burn time + Max g (not Apogee / Max Q)', () => {
    const m = metrics('anti_tank_atgm')
    expect(m).toContain('range')
    expect(m).toContain('burn_time')
    expect(m).toContain('max_g')
    expect(m).not.toContain('apogee')
    expect(m).not.toContain('max_q')
  })

  it('high-angle SAM profile shows Range alongside Apogee + Max g', () => {
    const m = metrics('surface_to_air_long_range')
    expect(m).toContain('apogee')
    expect(m).toContain('range')
    expect(m).toContain('max_g')
  })

  it('mid-angle artillery profile prioritises Range over Apogee', () => {
    const m = metrics('artillery_rocket')
    expect(m).toContain('range')
    expect(m).not.toContain('apogee')
  })

  it('glide profile shows Max Mach (hypersonic)', () => {
    const m = metrics('hypersonic_glide_vehicle')
    expect(m).toContain('max_mach')
    expect(m).toContain('range')
  })

  it('horizontal Max g range is wider than vertical (tactical missiles pull > 10g)', () => {
    const horizMaxG = getBadgeProfile('anti_tank_atgm').find(
      (b) => b.metric === 'max_g',
    )!
    const vertMaxG = getBadgeProfile('tactical_ballistic_missile').find(
      (b) => b.metric === 'max_g',
    )!
    expect(horizMaxG.range.ok[1]).toBeGreaterThan(vertMaxG.range.ok[1])
  })

  it('horizontal fineness band is wider than vertical (ATGMs run stubby)', () => {
    const horizFineness = getBadgeProfile('anti_tank_atgm').find(
      (b) => b.metric === 'fineness',
    )!
    const vertFineness = getBadgeProfile('tactical_ballistic_missile').find(
      (b) => b.metric === 'fineness',
    )!
    // Lower bound of ok band is lower (more permissive) for horizontal.
    expect(horizFineness.range.ok[0]).toBeLessThan(vertFineness.range.ok[0])
  })

  it('horizontal T/W band starts at 1.0 (no gravity loss at ignition)', () => {
    const tw = getBadgeProfile('anti_tank_atgm').find(
      (b) => b.metric === 'tw_liftoff',
    )!
    // J-R7.10.5-FOLLOWUP-2 — band widened from [1.0, 2.5] to ATGM
    // boost-realistic [3, 30]. The 1.0 floor stays (anything below
    // would mean the rocket can't even lift its own weight); 3.0 is
    // now the OK floor since real Kornet / TOW / Hellfire boost
    // T/W ≈ 5-7. Anything below 1.0 still trips RED.
    expect(tw.range.ok[0]).toBeGreaterThanOrEqual(1.0)
    expect(tw.range.warn![0]).toBeLessThanOrEqual(1.5)
  })

  // J-R7.10.5-FOLLOWUP-2 — Lock the realistic ATGM boost-phase band.
  // Pre-fix, every real ATGM at boost (Javelin T/W ≈ 26, Kornet ≈ 6)
  // RED-flagged because the band was cribbed from the SUSTAIN regime.
  // The widened band passes the real boost data without becoming a
  // free-for-all (warn ceiling 60 still rejects stale catalog
  // hydrations that produce T/W ≈ 100+).
  it('horizontal T/W band accommodates real ATGM boost-phase physics', () => {
    const tw = getBadgeProfile('anti_tank_atgm').find(
      (b) => b.metric === 'tw_liftoff',
    )!
    // Real-world boost-phase T/W reference table:
    //   Kornet (9M133)     T/W ≈ 5.7
    //   TOW (BGM-71)       T/W ≈ 7.4
    //   Hellfire boost     T/W ≈ 7.1
    //   Spike LR boost     T/W ≈ 21.9
    //   Javelin boost      T/W ≈ 25.5
    // Each of these must land inside the `ok` band (no RED on real
    // designs).
    const realAtgmTw = [5.7, 7.4, 7.1, 21.9, 25.5]
    for (const v of realAtgmTw) {
      expect(v).toBeGreaterThanOrEqual(tw.range.ok[0])
      expect(v).toBeLessThanOrEqual(tw.range.ok[1])
    }
    // A poisoned catalog hydration that produces T/W ≈ 41 (Qabthah1
    // with stale 5089 N thrust) should land in WARN (amber) — visible
    // to the operator but not fail-loud RED.
    expect(40.7).toBeGreaterThan(tw.range.ok[1])
    expect(40.7).toBeLessThanOrEqual(tw.range.warn![1])
  })

  it('every BadgeSpec exposes a non-empty label + valid range', () => {
    for (const fam of CANONICAL_FAMILIES) {
      for (const badge of getBadgeProfile(fam)) {
        expect(badge.label.length).toBeGreaterThan(0)
        expect(badge.range.ok[0]).toBeLessThanOrEqual(badge.range.ok[1])
        if (badge.range.warn) {
          expect(badge.range.warn[0]).toBeLessThanOrEqual(badge.range.warn[1])
          // warn band must enclose ok band on the upper side
          expect(badge.range.warn[1]).toBeGreaterThanOrEqual(
            badge.range.ok[1],
          )
        }
      }
    }
  })
})

// ─────────────────────────────────────────────────────────────────────
// deriveRangeM — vacuum trajectory approximation
// ─────────────────────────────────────────────────────────────────────

describe('deriveRangeM — vacuum trajectory', () => {
  it('returns 0 for non-positive apogee', () => {
    expect(deriveRangeM(0, 45)).toBe(0)
    expect(deriveRangeM(-100, 45)).toBe(0)
  })

  it('returns 0 for non-positive launch angle', () => {
    expect(deriveRangeM(1000, 0)).toBe(0)
    expect(deriveRangeM(1000, -10)).toBe(0)
  })

  it('returns 0 for vertical launch (angle = 90°)', () => {
    expect(deriveRangeM(1000, 90)).toBe(0)
  })

  it('matches 4 × apogee / tan(θ) for symmetric launch (45°)', () => {
    // tan(45°) = 1 → range = 4 × apogee
    expect(deriveRangeM(1000, 45)).toBeCloseTo(4000, 6)
  })

  it('shrinks range as the launch angle approaches 90°', () => {
    const r45 = deriveRangeM(1000, 45)
    const r60 = deriveRangeM(1000, 60)
    const r80 = deriveRangeM(1000, 80)
    expect(r60).toBeLessThan(r45)
    expect(r80).toBeLessThan(r60)
  })

  it('grows range as the launch angle approaches 0°', () => {
    const r45 = deriveRangeM(1000, 45)
    const r10 = deriveRangeM(1000, 10)
    expect(r10).toBeGreaterThan(r45)
  })

  it('scales linearly with apogee at fixed angle', () => {
    const a = deriveRangeM(500, 30)
    const b = deriveRangeM(1500, 30)
    expect(b).toBeCloseTo(a * 3, 6)
  })
})

// ─────────────────────────────────────────────────────────────────────
// isTacticalProfile — gates the Range badge formula choice
// ─────────────────────────────────────────────────────────────────────

describe('isTacticalProfile — J-R7.7.5.11', () => {
  it('returns false for null family (draft pre-identity)', () => {
    expect(isTacticalProfile(null)).toBe(false)
  })

  it('returns false for vertical-launch families (vacuum parabola applies)', () => {
    // sounding_rocket + launch_vehicle removed J-R7.7.5.23.
    expect(isTacticalProfile('tactical_ballistic_missile')).toBe(false)
  })

  it('returns false for glide family (boost-phase still vertical)', () => {
    expect(isTacticalProfile('hypersonic_glide_vehicle')).toBe(false)
  })

  it('returns true for every horizontal tactical family', () => {
    expect(isTacticalProfile('anti_tank_atgm')).toBe(true)
    expect(isTacticalProfile('air_to_ground_atgm')).toBe(true)
    expect(isTacticalProfile('anti_ship_missile')).toBe(true)
    expect(isTacticalProfile('anti_radiation_missile')).toBe(true)
    expect(isTacticalProfile('cruise_missile')).toBe(true)
    expect(isTacticalProfile('loitering_munition')).toBe(true)
    expect(isTacticalProfile('air_to_air_short_range')).toBe(true)
    expect(isTacticalProfile('air_to_air_medium_range')).toBe(true)
  })

  it('returns true for high-angle interceptor families', () => {
    expect(isTacticalProfile('surface_to_air_atbm')).toBe(true)
    expect(isTacticalProfile('surface_to_air_long_range')).toBe(true)
    expect(isTacticalProfile('surface_to_air_multirole')).toBe(true)
    expect(isTacticalProfile('manpads')).toBe(true)
  })

  it('returns true for mid-angle surface tactical families', () => {
    expect(isTacticalProfile('single_stage_tactical')).toBe(true)
    expect(isTacticalProfile('artillery_rocket')).toBe(true)
  })
})

// ─────────────────────────────────────────────────────────────────────
// deriveTacticalRangeM — energy-conservation glide range
// ─────────────────────────────────────────────────────────────────────
//
// Formula: range_m ≈ V_burnout² × (L/D)_family / (2 × g)
// Standard gravity g = 9.80665 m/s².
//
// These tests pin the formula's behaviour and the L/D table values
// (Fleeman "Tactical Missile Design" AIAA 2006 — order-of-magnitude
// engineering estimates). Tightening the values is allowed, but any
// change MUST keep the family ordering invariants in
// `family ordering invariants` below.

describe('deriveTacticalRangeM — J-R7.7.5.11', () => {
  const G = 9.80665

  // ── Null / degenerate inputs ──
  it('returns null when family is null', () => {
    expect(deriveTacticalRangeM(300, null)).toBeNull()
  })

  it('returns null when burnoutSpeed is null or undefined', () => {
    expect(deriveTacticalRangeM(null, 'anti_tank_atgm')).toBeNull()
    expect(deriveTacticalRangeM(undefined, 'anti_tank_atgm')).toBeNull()
  })

  it('returns null when burnoutSpeed is NaN or Infinity', () => {
    expect(deriveTacticalRangeM(Number.NaN, 'anti_tank_atgm')).toBeNull()
    expect(deriveTacticalRangeM(Number.POSITIVE_INFINITY, 'anti_tank_atgm')).toBeNull()
  })

  it('returns 0 for non-positive burnoutSpeed (degenerate design)', () => {
    expect(deriveTacticalRangeM(0, 'anti_tank_atgm')).toBe(0)
    expect(deriveTacticalRangeM(-100, 'anti_tank_atgm')).toBe(0)
  })

  // ── Vertical / glide families return null (helper misused) ──
  it('returns null for vertical-launch families (vacuum parabola is correct there)', () => {
    // sounding_rocket + launch_vehicle removed J-R7.7.5.23.
    expect(deriveTacticalRangeM(300, 'tactical_ballistic_missile')).toBeNull()
  })

  it('returns null for the glide family (boost phase is vertical)', () => {
    expect(deriveTacticalRangeM(300, 'hypersonic_glide_vehicle')).toBeNull()
  })

  // ── Quadratic scaling in burnout speed ──
  it('scales quadratically with burnout speed at fixed family', () => {
    const r1 = deriveTacticalRangeM(200, 'cruise_missile')!
    const r2 = deriveTacticalRangeM(400, 'cruise_missile')!
    expect(r2 / r1).toBeCloseTo(4, 6)
  })

  // ── Anchor: Qabthah1-class ATGM ──
  //
  // Documents the bug-fix anchor case. For an ATGM with V_burnout ≈
  // 314 m/s, the energy formula yields ~4 km — in the same
  // engineering ballpark as published short-range ATGM envelopes.
  // The vacuum-parabola formula on the same vehicle (5° launch, ~35 m
  // apogee) yielded 200 km — physically wrong.
  it('produces ATGM-class range (~4 km) for ATGM V_bo ≈ 314 m/s', () => {
    const r = deriveTacticalRangeM(314, 'anti_tank_atgm')!
    expect(r).toBeCloseTo((314 * 314 * 0.8) / (2 * G), 3)
    expect(r / 1000).toBeGreaterThan(2)
    expect(r / 1000).toBeLessThan(6)
  })

  // ── Family ordering invariants ──
  //
  // These pin the qualitative ordering (cruise > anti-ship > AAM-MR >
  // SAM-LR > AAM-SR > SAM-ATBM > MANPADS > ATGM > AAM-SR-atgm > artillery)
  // without locking down precise L/D values, so future refinements
  // (replacing the table with a per-design aero solver) don't churn
  // these tests.
  it('cruise-missile range > anti-ship range > AAM-MR range (wing-borne ordering)', () => {
    const V = 500
    const cruise = deriveTacticalRangeM(V, 'cruise_missile')!
    const antiShip = deriveTacticalRangeM(V, 'anti_ship_missile')!
    const aamMr = deriveTacticalRangeM(V, 'air_to_air_medium_range')!
    expect(cruise).toBeGreaterThan(antiShip)
    expect(antiShip).toBeGreaterThan(aamMr)
  })

  it('AAM-MR range > AAM-SR range (more wing area)', () => {
    const V = 600
    const mr = deriveTacticalRangeM(V, 'air_to_air_medium_range')!
    const sr = deriveTacticalRangeM(V, 'air_to_air_short_range')!
    expect(mr).toBeGreaterThan(sr)
  })

  it('MANPADS range > ATGM range (slightly better fins than wireline ATGM)', () => {
    const V = 400
    const manpads = deriveTacticalRangeM(V, 'manpads')!
    const atgm = deriveTacticalRangeM(V, 'anti_tank_atgm')!
    expect(manpads).toBeGreaterThan(atgm)
  })

  it('artillery range < single-stage tactical range (no lift contribution)', () => {
    const V = 500
    const arty = deriveTacticalRangeM(V, 'artillery_rocket')!
    const tac = deriveTacticalRangeM(V, 'single_stage_tactical')!
    expect(arty).toBeLessThan(tac)
  })

  // ── Live Design Feedback contract (SR-UX-045) ──
  //
  // The badge must respond monotonically to design parameter changes.
  // Quadratic scaling already covers the V_bo dimension; L/D is fixed
  // per family today (per-design solver deferred to J-R7.7.5.12+).
  it('Live Design Feedback contract: monotonic in V_burnout for every tactical family', () => {
    const tactical: CanonicalFamily[] = [
      'anti_tank_atgm',
      'air_to_ground_atgm',
      'anti_ship_missile',
      'anti_radiation_missile',
      'cruise_missile',
      'loitering_munition',
      'air_to_air_short_range',
      'air_to_air_medium_range',
      'surface_to_air_atbm',
      'surface_to_air_long_range',
      'surface_to_air_multirole',
      'manpads',
      'single_stage_tactical',
      'artillery_rocket',
    ]
    for (const fam of tactical) {
      const low = deriveTacticalRangeM(100, fam)!
      const high = deriveTacticalRangeM(500, fam)!
      expect(high).toBeGreaterThan(low)
    }
  })

  // ── J-F-G.1 (2026-06-05) — derived L/D consumes the per-spec
  // value instead of the family constant when supplied.
  describe('J-F-G.1 — derived L/D wins over family constant', () => {
    it('uses derivedTrimLd when > 0 (overrides family fallback)', () => {
      const V = 300
      const familyOnly = deriveTacticalRangeM(V, 'anti_tank_atgm')!
      // L/D family = 0.8; supply 1.5 → range scales by 1.5/0.8 = 1.875
      const withDerived = deriveTacticalRangeM(V, 'anti_tank_atgm', 1.5)!
      expect(withDerived).toBeCloseTo(familyOnly * (1.5 / 0.8), 5)
    })

    it('falls back to family constant when derivedTrimLd is null', () => {
      const V = 300
      const a = deriveTacticalRangeM(V, 'anti_tank_atgm', null)!
      const b = deriveTacticalRangeM(V, 'anti_tank_atgm')!
      expect(a).toBe(b)
    })

    it('falls back to family constant when derivedTrimLd is 0 (degenerate)', () => {
      // 0.0 is the C++ helper's sentinel for "spec was degenerate;
      // fall back". The TS consumer MUST honour that.
      const V = 300
      const fam = deriveTacticalRangeM(V, 'anti_tank_atgm')!
      const withZero = deriveTacticalRangeM(V, 'anti_tank_atgm', 0)!
      expect(withZero).toBe(fam)
    })

    it('falls back to family constant when derivedTrimLd is negative / NaN', () => {
      const V = 300
      const fam = deriveTacticalRangeM(V, 'anti_tank_atgm')!
      expect(deriveTacticalRangeM(V, 'anti_tank_atgm', -1.0)).toBe(fam)
      expect(deriveTacticalRangeM(V, 'anti_tank_atgm', Number.NaN)).toBe(fam)
    })

    it('responds monotonically — bigger derived L/D ⇒ longer range', () => {
      // The founding bug: pre-J-F-G the badge ignored geometry, so
      // changing the L/D would NOT change the displayed range. This
      // test pins the post-fix behavior.
      const V = 300
      const small = deriveTacticalRangeM(V, 'anti_tank_atgm', 0.5)!
      const medium = deriveTacticalRangeM(V, 'anti_tank_atgm', 1.0)!
      const big = deriveTacticalRangeM(V, 'anti_tank_atgm', 2.5)!
      expect(medium).toBeGreaterThan(small)
      expect(big).toBeGreaterThan(medium)
      expect(big / small).toBeCloseTo(2.5 / 0.5, 5)
    })

    it('derived path works for cruise/anti-ship/AAM families too', () => {
      // The derived L/D path is family-agnostic — any tactical
      // family accepts the override.
      const V = 500
      const families: CanonicalFamily[] = [
        'cruise_missile', 'anti_ship_missile',
        'air_to_air_medium_range', 'surface_to_air_long_range',
      ]
      for (const fam of families) {
        const withDerived = deriveTacticalRangeM(V, fam, 5.0)!
        const expected = (V * V * 5.0) / (2 * G)
        expect(withDerived).toBeCloseTo(expected, 3)
      }
    })

    it('uses derivedTrimLd even when family is null', () => {
      // The bottom design-warning panel is data-only: when the WASM
      // supplies per-spec L/D, the range estimate must not need a
      // classification label.
      const V = 300
      expect(deriveTacticalRangeM(V, null, 1.5)).toBeCloseTo(
        (V * V * 1.5) / (2 * G),
        3,
      )
    })
  })
})
