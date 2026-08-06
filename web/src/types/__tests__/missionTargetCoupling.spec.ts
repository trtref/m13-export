// SPDX-License-Identifier: Apache-2.0
//
// J-R7.51 (GAP D) — unit tests for the mission-regime ↔ target-type coupling.
//
// These pure helpers are the genuine lever that makes the Stage 2.1 "Mission
// type" value DRIVE the target page (pre-J-R7.51 the value changed nothing).
// The mappings mirror the backend persisted-scenario consistency rule:
// data-collection ⟺ none) + the regime semantics in MISSIONTYPE_META.
//
// @req SR-DSN-ENUMS-001 Rule #16 Rule #18
import { describe, expect, it } from 'vitest'
import {
  MISSION_TYPES,
  TARGET_TYPES,
  MISSION_TYPE_ALLOWED_TARGETS,
  MISSION_TYPE_DEFAULT_TARGET,
  allowedTargetTypesFor,
  isTargetTypeCompatible,
  forcedTargetTypeFor,
  reconcileTargetType,
  reconcileTargetSelection,
  targetTypeChangePatch,
} from '@/types/simulationScenario'
import type { StationaryTargetSpec } from '@/types/simulationScenario'

const STATIONARY: StationaryTargetSpec = {
  type: 'stationary', lat_deg: 33, lon_deg: 35, alt_m: 0,
  facility: 'bridge', radius_m: 5, cep_m: 5, tot_s: null,
}

describe('MISSION_TYPE_ALLOWED_TARGETS — coverage + backend parity', () => {
  it('maps every Stage 2.1 regime', () => {
    expect(Object.keys(MISSION_TYPE_ALLOWED_TARGETS).sort()).toEqual(
      [...MISSION_TYPES].sort(),
    )
  })

  it('data-collection ⟺ none (backend scenario-sign HARD rule)', () => {
    expect(MISSION_TYPE_ALLOWED_TARGETS['data-collection']).toEqual(['none'])
  })

  it('intercept → moving | stationary (PN homes on a track OR a fixed point)', () => {
    expect(MISSION_TYPE_ALLOWED_TARGETS.intercept).toEqual(['moving', 'stationary'])
    expect(MISSION_TYPE_ALLOWED_TARGETS.intercept).not.toContain('area')
    expect(MISSION_TYPE_ALLOWED_TARGETS.intercept).not.toContain('none')
  })

  it('ballistic / glide ⇒ fixed point or area, never moving / none', () => {
    for (const regime of ['ballistic', 'glide'] as const) {
      const set = MISSION_TYPE_ALLOWED_TARGETS[regime]
      expect(set).toContain('stationary')
      expect(set).toContain('area')
      expect(set).not.toContain('moving')
      expect(set).not.toContain('none')
    }
  })

  it('cruise admits land-attack (stationary/area) AND anti-ship (moving)', () => {
    expect(MISSION_TYPE_ALLOWED_TARGETS.cruise).toContain('moving')
    expect(MISSION_TYPE_ALLOWED_TARGETS.cruise).toContain('stationary')
    expect(MISSION_TYPE_ALLOWED_TARGETS.cruise).not.toContain('none')
  })

  it('only data-collection may be targetless', () => {
    for (const regime of MISSION_TYPES) {
      const hasNone = MISSION_TYPE_ALLOWED_TARGETS[regime].includes('none')
      expect(hasNone).toBe(regime === 'data-collection')
    }
  })
})

describe('allowedTargetTypesFor', () => {
  it('null regime ⇒ no constraint (every target type)', () => {
    expect([...allowedTargetTypesFor(null)].sort()).toEqual([...TARGET_TYPES].sort())
  })
  it('returns the regime set', () => {
    expect(allowedTargetTypesFor('intercept')).toEqual(['moving', 'stationary'])
  })
})

describe('isTargetTypeCompatible', () => {
  it('accepts a compatible pair, rejects an incompatible one', () => {
    expect(isTargetTypeCompatible('intercept', 'moving')).toBe(true)
    expect(isTargetTypeCompatible('intercept', 'stationary')).toBe(true)
    expect(isTargetTypeCompatible('intercept', 'area')).toBe(false)
    expect(isTargetTypeCompatible('data-collection', 'none')).toBe(true)
    expect(isTargetTypeCompatible('data-collection', 'stationary')).toBe(false)
  })
  it('null regime accepts anything', () => {
    expect(isTargetTypeCompatible(null, 'none')).toBe(true)
    expect(isTargetTypeCompatible(null, 'moving')).toBe(true)
  })
})

describe('forcedTargetTypeFor — single-target regimes', () => {
  it('only data-collection admits exactly one (none)', () => {
    expect(forcedTargetTypeFor('data-collection')).toBe('none')
  })
  it('multi-target regimes force nothing (including intercept: moving|stationary)', () => {
    expect(forcedTargetTypeFor('intercept')).toBeNull()
    expect(forcedTargetTypeFor('ballistic')).toBeNull()
    expect(forcedTargetTypeFor('glide')).toBeNull()
    expect(forcedTargetTypeFor('cruise')).toBeNull()
    expect(forcedTargetTypeFor(null)).toBeNull()
  })
})

describe('MISSION_TYPE_DEFAULT_TARGET — preferred auto-fill', () => {
  it('every default is a member of its own allowed set', () => {
    for (const mt of MISSION_TYPES) {
      expect(MISSION_TYPE_ALLOWED_TARGETS[mt]).toContain(
        MISSION_TYPE_DEFAULT_TARGET[mt],
      )
    }
  })
  it('intercept prefers moving; data-collection none; the rest stationary', () => {
    expect(MISSION_TYPE_DEFAULT_TARGET.intercept).toBe('moving')
    expect(MISSION_TYPE_DEFAULT_TARGET['data-collection']).toBe('none')
    expect(MISSION_TYPE_DEFAULT_TARGET.ballistic).toBe('stationary')
  })
})

describe('reconcileTargetType — the value drives the target', () => {
  it('keeps a compatible current pick', () => {
    expect(reconcileTargetType('ballistic', 'stationary')).toBe('stationary')
    expect(reconcileTargetType('cruise', 'moving')).toBe('moving')
    expect(reconcileTargetType('intercept', 'stationary')).toBe('stationary')
  })
  it('applies the preferred default when missing or incompatible', () => {
    expect(reconcileTargetType('data-collection', 'stationary')).toBe('none')
    expect(reconcileTargetType('intercept', null)).toBe('moving')
    expect(reconcileTargetType('intercept', 'area')).toBe('moving')
    expect(reconcileTargetType('ballistic', 'moving')).toBe('stationary')
    expect(reconcileTargetType('glide', 'none')).toBe('stationary')
  })
  it('null regime keeps the current value (no constraint)', () => {
    expect(reconcileTargetType(null, 'stationary')).toBe('stationary')
    expect(reconcileTargetType(null, null)).toBeNull()
  })
})

describe('targetTypeChangePatch — keeps target consistent across the persist-wire', () => {
  it('A→B clears a now-mismatched target so the PATCH does not 422 (Rule #115)', () => {
    // stationary target left over, switching to area ⇒ target must be cleared
    // (server _target_matches_target_type would 422 the {area, stationary} pair).
    expect(targetTypeChangePatch('area', STATIONARY)).toEqual({
      targetType: 'area',
      target: null,
    })
  })

  it('same variant preserves a matching target without churn', () => {
    expect(targetTypeChangePatch('stationary', STATIONARY)).toEqual({
      targetType: 'stationary',
    })
  })

  it('keeps target=undefined-in-patch when there is no target yet', () => {
    expect(targetTypeChangePatch('moving', null)).toEqual({ targetType: 'moving' })
  })

  it('does not clear when the new type is null (no constraint, bit-exact)', () => {
    expect(targetTypeChangePatch(null, STATIONARY)).toEqual({ targetType: null })
  })

  it('B→A also clears the payload from the previous variant', () => {
    const moving = {
      type: 'moving' as const,
      vehicle: 'aircraft' as const,
      initial_lat_deg: 33,
      initial_lon_deg: 35,
      initial_alt_m: 1000,
      speed_mps: 200,
      heading_deg: 90,
      maneuverability_g: 2,
      maneuver_g: 0,
      maneuver_dir: 'right' as const,
      maneuver_kind: 'constant' as const,
      maneuver_freq_rad_s: 0,
    }
    expect(targetTypeChangePatch('stationary', moving)).toEqual({
      targetType: 'stationary',
      target: null,
    })
  })
})

describe('reconcileTargetSelection — persistence boundary', () => {
  it('drops a stale payload under a different discriminator', () => {
    expect(
      reconcileTargetSelection({ targetType: 'moving', target: STATIONARY }),
    ).toEqual({ targetType: 'moving', target: null })
  })

  it('preserves a correlated pair exactly', () => {
    expect(
      reconcileTargetSelection({ targetType: 'stationary', target: STATIONARY }),
    ).toEqual({ targetType: 'stationary', target: STATIONARY })
  })
})
