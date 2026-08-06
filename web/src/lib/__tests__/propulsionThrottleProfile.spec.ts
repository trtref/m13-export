// SPDX-License-Identifier: Apache-2.0
//
// J-R3.7.4-THROTTLE — Vitest guards for `liquidThrottlePolicyToProfile`
// and the throttle-aware `composerStageToOverride` path.
//
// Locks the wire-shape contract for the J-R3.7.4-THROTTLE extension:
//
//   1. `constant` policy → `null` profile → translator omits
//      `throttle_profile` entirely, preserving bit-exact legacy path.
//   2. `linear-ramp` policy → 2-waypoint linear profile starting at
//      t=0 and ending at the ramp duration.
//   3. `waypoints` policy → 1:1 wire-shape (filtering empty rows).
//   4. Malformed policies → null (UI fails safe, server never sees
//      a known-bad payload).
//
// The wire profiles must match the server's `LiquidThrottleProfile`
// invariants — every invariant tested here is the same one the
// server's Pydantic validator enforces.
//
// @req SR-PROP-THROTTLE-001
import { describe, expect, it } from 'vitest'

import {
  LIQUID_DEFAULTS,
  type LiquidThrottlePolicy,
  type StagePreviewInput,
} from '@/api/propulsionPreview'
import {
  composerStageToOverride,
  liquidThrottlePolicyToProfile,
} from '../propulsionOverride'

function liquidStage(policy?: LiquidThrottlePolicy): StagePreviewInput {
  return {
    name: 'Sustainer',
    kind: 'liquid',
    dry_mass_kg: 50,
    propellant_mass_kg: 100,
    liquid: {
      ...LIQUID_DEFAULTS,
      ...(policy ? { throttle_policy: policy } : {}),
    },
  }
}

// ===========================================================================
// 1. liquidThrottlePolicyToProfile — policy → wire shape
// ===========================================================================

describe('liquidThrottlePolicyToProfile', () => {
  describe('constant mode', () => {
    it('returns null', () => {
      expect(liquidThrottlePolicyToProfile({ mode: 'constant' })).toBeNull()
    })

    it('returns null for undefined policy (legacy)', () => {
      expect(liquidThrottlePolicyToProfile(undefined)).toBeNull()
    })
  })

  describe('linear-ramp mode', () => {
    it('builds a 2-waypoint linear profile', () => {
      const profile = liquidThrottlePolicyToProfile({
        mode: 'linear-ramp',
        start: 0.5,
        end: 1.0,
        ramp_duration_s: 2.0,
      })
      expect(profile).toEqual({
        time_s: [0.0, 2.0],
        throttle: [0.5, 1.0],
        interp: 'linear',
      })
    })

    it('rejects start > 1', () => {
      expect(
        liquidThrottlePolicyToProfile({
          mode: 'linear-ramp', start: 1.5, end: 1.0, ramp_duration_s: 2.0,
        }),
      ).toBeNull()
    })

    it('rejects end < 0', () => {
      expect(
        liquidThrottlePolicyToProfile({
          mode: 'linear-ramp', start: 0.5, end: -0.1, ramp_duration_s: 2.0,
        }),
      ).toBeNull()
    })

    it('rejects zero duration', () => {
      expect(
        liquidThrottlePolicyToProfile({
          mode: 'linear-ramp', start: 0.5, end: 1.0, ramp_duration_s: 0.0,
        }),
      ).toBeNull()
    })

    it('rejects NaN inputs', () => {
      expect(
        liquidThrottlePolicyToProfile({
          mode: 'linear-ramp', start: NaN, end: 1.0, ramp_duration_s: 2.0,
        }),
      ).toBeNull()
    })
  })

  describe('waypoints mode', () => {
    it('builds a profile from valid waypoints', () => {
      const profile = liquidThrottlePolicyToProfile({
        mode: 'waypoints',
        waypoints: [
          { t: 0.0, throttle: 1.0 },
          { t: 2.0, throttle: 0.6 },
          { t: 5.0, throttle: 0.5 },
        ],
        interp: 'zoh',
      })
      expect(profile).toEqual({
        time_s: [0.0, 2.0, 5.0],
        throttle: [1.0, 0.6, 0.5],
        interp: 'zoh',
      })
    })

    it('defaults interp to zoh when omitted', () => {
      const profile = liquidThrottlePolicyToProfile({
        mode: 'waypoints',
        waypoints: [
          { t: 0.0, throttle: 1.0 },
          { t: 1.0, throttle: 0.7 },
        ],
      })
      expect(profile?.interp).toBe('zoh')
    })

    it('rejects single-waypoint profile', () => {
      expect(
        liquidThrottlePolicyToProfile({
          mode: 'waypoints',
          waypoints: [{ t: 0.0, throttle: 1.0 }],
        }),
      ).toBeNull()
    })

    it('rejects non-zero start time (server invariant)', () => {
      expect(
        liquidThrottlePolicyToProfile({
          mode: 'waypoints',
          waypoints: [
            { t: 0.1, throttle: 1.0 },
            { t: 1.0, throttle: 0.5 },
          ],
        }),
      ).toBeNull()
    })

    it('rejects non-monotonic timestamps', () => {
      expect(
        liquidThrottlePolicyToProfile({
          mode: 'waypoints',
          waypoints: [
            { t: 0.0, throttle: 1.0 },
            { t: 2.0, throttle: 0.5 },
            { t: 1.0, throttle: 0.3 },
          ],
        }),
      ).toBeNull()
    })

    it('rejects throttle outside [0, 1]', () => {
      expect(
        liquidThrottlePolicyToProfile({
          mode: 'waypoints',
          waypoints: [
            { t: 0.0, throttle: 1.5 },
            { t: 1.0, throttle: 0.5 },
          ],
        }),
      ).toBeNull()
    })

    it('filters malformed rows before validation', () => {
      // An empty row mid-table should be dropped (UI editors love
      // these). Result keeps the surviving 2 valid rows.
      const profile = liquidThrottlePolicyToProfile({
        mode: 'waypoints',
        waypoints: [
          { t: 0.0, throttle: 1.0 },
          { t: NaN, throttle: 0.7 },
          { t: 1.0, throttle: 0.5 },
        ],
      })
      // After filtering: [{0, 1.0}, {1, 0.5}] — survives validation.
      expect(profile).toEqual({
        time_s: [0.0, 1.0],
        throttle: [1.0, 0.5],
        interp: 'zoh',
      })
    })

    it('rejects oversized profile (>256 waypoints)', () => {
      const tooMany = Array.from({ length: 257 }, (_, i) => ({
        t: i, throttle: 0.5,
      }))
      expect(
        liquidThrottlePolicyToProfile({
          mode: 'waypoints',
          waypoints: tooMany,
        }),
      ).toBeNull()
    })
  })
})

// ===========================================================================
// 2. composerStageToOverride — throttle-policy integration
// ===========================================================================

describe('composerStageToOverride — throttle policy', () => {
  it('emits no throttle_profile for constant policy (bit-exact legacy)', () => {
    const stage = liquidStage({ mode: 'constant' })
    const wire = composerStageToOverride(stage)
    expect(wire).not.toBeNull()
    expect(wire!.liquid).toBeDefined()
    expect(wire!.liquid).not.toHaveProperty('throttle_profile')
  })

  it('emits no throttle_profile when policy is absent (legacy)', () => {
    const stage: StagePreviewInput = {
      name: 'Sustainer',
      kind: 'liquid',
      dry_mass_kg: 50,
      propellant_mass_kg: 100,
      liquid: { ...LIQUID_DEFAULTS },
    }
    if (stage.liquid) delete stage.liquid.throttle_policy
    const wire = composerStageToOverride(stage)
    expect(wire!.liquid).not.toHaveProperty('throttle_profile')
  })

  it('attaches throttle_profile for linear-ramp policy', () => {
    const stage = liquidStage({
      mode: 'linear-ramp',
      start: 0.6,
      end: 1.0,
      ramp_duration_s: 1.5,
    })
    const wire = composerStageToOverride(stage)
    expect(wire!.liquid).toHaveProperty('throttle_profile')
    expect(wire!.liquid!.throttle_profile).toEqual({
      time_s: [0.0, 1.5],
      throttle: [0.6, 1.0],
      interp: 'linear',
    })
  })

  it('attaches throttle_profile for waypoints policy', () => {
    const stage = liquidStage({
      mode: 'waypoints',
      waypoints: [
        { t: 0.0, throttle: 1.0 },
        { t: 3.0, throttle: 0.6 },
        { t: 10.0, throttle: 0.5 },
      ],
      interp: 'linear',
    })
    const wire = composerStageToOverride(stage)
    expect(wire!.liquid!.throttle_profile).toEqual({
      time_s: [0.0, 3.0, 10.0],
      throttle: [1.0, 0.6, 0.5],
      interp: 'linear',
    })
  })

  it('omits throttle_profile when waypoints policy is malformed', () => {
    // Malformed policy → liquidThrottlePolicyToProfile returns null
    // → translator falls back to scalar (no throttle_profile field).
    // The run still goes through as a legacy scalar override.
    const stage = liquidStage({
      mode: 'waypoints',
      waypoints: [
        { t: 0.1, throttle: 1.0 },  // doesn't start at 0
        { t: 1.0, throttle: 0.5 },
      ],
    })
    const wire = composerStageToOverride(stage)
    expect(wire!.liquid).not.toHaveProperty('throttle_profile')
    expect(wire!.liquid!.throttle_command).toBe(LIQUID_DEFAULTS.throttle)
  })

  it('preserves scalar throttle_command as baseline regardless of policy', () => {
    // The scalar `throttle` field is ALWAYS emitted as
    // `throttle_command` so the server has a sensible baseline if
    // the profile is somehow stripped. The profile overrides it
    // server-side per tick.
    const stage = liquidStage({
      mode: 'linear-ramp',
      start: 0.5,
      end: 1.0,
      ramp_duration_s: 1.0,
    })
    if (stage.liquid) stage.liquid.throttle = 0.8
    const wire = composerStageToOverride(stage)
    expect(wire!.liquid!.throttle_command).toBe(0.8)
    expect(wire!.liquid).toHaveProperty('throttle_profile')
  })
})
