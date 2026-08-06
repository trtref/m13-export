/**
 * J-R7.21.25 — `deriveLauncherConfigForRocket` tests.
 *
 * The composer wraps a small physical-scaling table; the tests lock
 * the contract so future refactors don't silently produce
 * sub-physical launcher dimensions (the 2026-05-24 "تصميم تافه"
 * incident — operator perceived a 1 m default tube under a 5 m
 * rocket as a "tiny disc" because no scaling existed).
 *
 * Coverage (Rule #29 essential 9 + adversarial):
 *
 *   1. Every archetype returns a non-empty config when the rocket
 *      spec has finite dimensions (free_body excluded).
 *   2. `tube_length_m` ≈ rocket length × 1.05 for tube + soft_tube.
 *   3. `silo_depth_m` ≈ rocket length × 1.5.
 *   4. `tower_height_m` floored at 30 m for tiny rockets.
 *   5. `carrier_length_m` ≈ rocket length × 6.5 for aircraft.
 *   6. Explicit config wins per-field, undefined doesn't override.
 *   7. Free body returns `{}` (no scaling to apply).
 *   8. Adversarial — NaN / Infinity / zero rocket dims fall back
 *      to the explicit config (no NaN-poisoned launcher geometry).
 *   9. Purity — same inputs produce identical outputs.
 *  10. Integration — derived config + `buildLauncher` produce a
 *      launcher mesh whose `total_height_m` scales with the rocket.
 *
 * @req SR-LAUNCH-3D-001 SR-LAUNCH-UI-001
 */
import { describe, it, expect } from 'vitest'

import { buildLauncher } from '@/composers/buildLauncher'
import {
  deriveLauncherConfigForRocket,
  reconcileLauncherConfigInvariants,
  representativeLauncherConfig,
} from '@/composers/launcherScale'
import { LAUNCHER_ARCHETYPES, type LauncherArchetype, type RocketSpec } from '@/types/rocket'

// ---------------------------------------------------------------------------
// Test fixtures
// ---------------------------------------------------------------------------

/**
 * Minimal rocket spec — only the fields the helper actually reads
 * (`body.length_m`, `nose.length_m`, `ref_diameter_m`). Cast to
 * `RocketSpec` so we don't have to fill the full type. The helper
 * is explicitly designed to ignore everything else.
 */
function makeRocket(length_m: number, diameter_m: number): RocketSpec {
  return {
    body: { length_m: length_m * 0.8, radius_m: diameter_m / 2 },
    nose: { type: 'tangent_ogive', length_m: length_m * 0.2, base_radius_m: diameter_m / 2 },
    ref_diameter_m: diameter_m,
  } as unknown as RocketSpec
}

// ---------------------------------------------------------------------------
// 1. Every archetype returns a non-empty config (free_body excluded)
// ---------------------------------------------------------------------------

describe('deriveLauncherConfigForRocket — dispatch coverage', () => {
  const rocket5m = makeRocket(5.0, 0.30)

  it.each([...LAUNCHER_ARCHETYPES])(
    '%s — returns a config object',
    (archetype) => {
      const cfg = deriveLauncherConfigForRocket(
        archetype as LauncherArchetype,
        rocket5m,
      )
      expect(cfg).toBeDefined()
      expect(typeof cfg).toBe('object')
    },
  )

  it('free_body returns empty config (no scaling to apply)', () => {
    const cfg = deriveLauncherConfigForRocket('free_body', rocket5m)
    expect(cfg).toEqual({})
  })

  it.each(
    LAUNCHER_ARCHETYPES.filter((a) => a !== 'free_body'),
  )('%s — populates at least one scaled field', (archetype) => {
    const cfg = deriveLauncherConfigForRocket(
      archetype as LauncherArchetype,
      rocket5m,
    )
    expect(Object.keys(cfg).length).toBeGreaterThan(0)
  })
})

// ---------------------------------------------------------------------------
// 2-5. Per-archetype physical scaling math
// ---------------------------------------------------------------------------

describe('deriveLauncherConfigForRocket — scaling math', () => {
  const rocket = makeRocket(5.0, 0.30)

  it('tube — length × 1.05, diameter × 1.08', () => {
    const cfg = deriveLauncherConfigForRocket('tube', rocket)
    expect(cfg.tube_length_m).toBeCloseTo(5.0 * 1.05, 6)
    expect(cfg.tube_inner_diameter_m).toBeCloseTo(0.30 * 1.08, 6)
  })

  it('soft_tube — same scaling as tube', () => {
    const cfg = deriveLauncherConfigForRocket('soft_tube', rocket)
    expect(cfg.tube_length_m).toBeCloseTo(5.0 * 1.05, 6)
    expect(cfg.tube_inner_diameter_m).toBeCloseTo(0.30 * 1.08, 6)
  })

  it('canister_vls — height × 1.1, diameter × 1.15', () => {
    const cfg = deriveLauncherConfigForRocket('canister_vls', rocket)
    expect(cfg.canister_length_m).toBeCloseTo(5.0 * 1.1, 6)
    expect(cfg.canister_inner_diameter_m).toBeCloseTo(0.30 * 1.15, 6)
  })

  it('silo — depth × 1.5, diameter × 1.8', () => {
    const cfg = deriveLauncherConfigForRocket('silo', rocket)
    expect(cfg.silo_depth_m).toBeCloseTo(5.0 * 1.5, 6)
    expect(cfg.silo_inner_diameter_m).toBeCloseTo(0.30 * 1.8, 6)
  })

  it('rail — length × 0.95 and effective ≤ length (J-GAP14)', () => {
    const cfg = deriveLauncherConfigForRocket('rail', rocket)
    expect(cfg.rail_length_m).toBeCloseTo(5.0 * 0.95, 6)
    expect(cfg.rail_effective_length_m).toBeDefined()
    expect(cfg.rail_effective_length_m!).toBeLessThanOrEqual(cfg.rail_length_m!)
    expect(cfg.rail_effective_length_m!).toBeGreaterThan(0)
  })

  it('tel — rail_length × 0.95 and effective ≤ length (J-GAP14)', () => {
    const cfg = deriveLauncherConfigForRocket('tel', rocket)
    expect(cfg.rail_length_m).toBeCloseTo(5.0 * 0.95, 6)
    expect(cfg.rail_effective_length_m!).toBeLessThanOrEqual(cfg.rail_length_m!)
  })

  it('rail — short rocket cannot leave default effective > length', () => {
    // Founding Qabthah1-class: length≈1.7 → rail≈1.6; C++ default
    // effective was 4.85 → Aborted(undefined) before reconcile.
    const cfg = deriveLauncherConfigForRocket('rail', makeRocket(1.7, 0.12))
    expect(cfg.rail_length_m!).toBeLessThan(4.85)
    expect(cfg.rail_effective_length_m!).toBeLessThanOrEqual(cfg.rail_length_m!)
  })

  it('reconcile — explicit short rail_length clamps stale effective', () => {
    const cfg = reconcileLauncherConfigInvariants({
      rail_length_m: 1.6,
      rail_effective_length_m: 4.85,
    })
    expect(cfg.rail_effective_length_m!).toBeLessThanOrEqual(1.6)
  })

  it('tower — max(length × 1.6, 30) — tall rocket exceeds floor', () => {
    const cfg = deriveLauncherConfigForRocket('tower', makeRocket(50.0, 3.0))
    expect(cfg.tower_height_m).toBeCloseTo(50.0 * 1.6, 6)
  })

  it('tower — tiny rocket lands on the 30 m floor', () => {
    // 5 m × 1.6 = 8 m < 30 → floor wins.
    const cfg = deriveLauncherConfigForRocket('tower', rocket)
    expect(cfg.tower_height_m).toBe(30.0)
  })

  it.each(['aircraft_pylon', 'aircraft_rail'] as const)(
    '%s — carrier_length × 6.5',
    (archetype) => {
      const cfg = deriveLauncherConfigForRocket(archetype, rocket)
      expect(cfg.carrier_length_m).toBeCloseTo(5.0 * 6.5, 6)
    },
  )
})

// ---------------------------------------------------------------------------
// 6. Explicit config wins per-field
// ---------------------------------------------------------------------------

describe('deriveLauncherConfigForRocket — explicit override semantics', () => {
  const rocket = makeRocket(5.0, 0.30)

  it('explicit field wins over derived', () => {
    const cfg = deriveLauncherConfigForRocket('tube', rocket, {
      tube_length_m: 100.0,
    })
    expect(cfg.tube_length_m).toBe(100.0)
    // Other derived fields still present.
    expect(cfg.tube_inner_diameter_m).toBeCloseTo(0.30 * 1.08, 6)
  })

  it('explicit undefined does NOT override (real value wins)', () => {
    const cfg = deriveLauncherConfigForRocket('tube', rocket, {
      tube_length_m: undefined,
    })
    // Explicit undefined was discarded → derived value used.
    expect(cfg.tube_length_m).toBeCloseTo(5.0 * 1.05, 6)
  })

  it('explicit fields the helper does not auto-derive pass through', () => {
    const cfg = deriveLauncherConfigForRocket('tube', rocket, {
      barrel_length_m: 0.5,
    })
    expect(cfg.barrel_length_m).toBe(0.5)
    expect(cfg.tube_length_m).toBeCloseTo(5.0 * 1.05, 6)
  })
})

// ---------------------------------------------------------------------------
// 7. Adversarial — bad rocket dims fall back gracefully (Rule #12)
// ---------------------------------------------------------------------------

describe('deriveLauncherConfigForRocket — Rule #12 adversarial', () => {
  it('null rocket spec returns the explicit config unchanged', () => {
    const cfg = deriveLauncherConfigForRocket('tube', null, {
      tube_length_m: 2.5,
    })
    expect(cfg).toEqual({ tube_length_m: 2.5 })
  })

  it('null rocket spec + no explicit config returns {}', () => {
    expect(deriveLauncherConfigForRocket('tube', null)).toEqual({})
  })

  it('NaN rocket length falls back to explicit config (no NaN poisoning)', () => {
    const bad = makeRocket(NaN, 0.30)
    const cfg = deriveLauncherConfigForRocket('tube', bad, {
      tube_inner_diameter_m: 0.5,
    })
    expect(cfg).toEqual({ tube_inner_diameter_m: 0.5 })
  })

  it('Infinity rocket diameter falls back to explicit config', () => {
    const bad = makeRocket(5.0, Infinity)
    const cfg = deriveLauncherConfigForRocket('silo', bad)
    expect(cfg).toEqual({})
  })

  it('zero / negative rocket dims fall back to explicit config', () => {
    expect(deriveLauncherConfigForRocket('tube', makeRocket(0, 0.30))).toEqual({})
    expect(deriveLauncherConfigForRocket('tube', makeRocket(5, 0))).toEqual({})
    expect(deriveLauncherConfigForRocket('tube', makeRocket(-1, 0.30))).toEqual({})
  })
})

// ---------------------------------------------------------------------------
// 8. Purity — same inputs ⇒ identical outputs
// ---------------------------------------------------------------------------

describe('deriveLauncherConfigForRocket — purity', () => {
  it.each([...LAUNCHER_ARCHETYPES])(
    '%s — deterministic over repeated calls',
    (archetype) => {
      const rocket = makeRocket(5.0, 0.30)
      const a = deriveLauncherConfigForRocket(archetype as LauncherArchetype, rocket)
      const b = deriveLauncherConfigForRocket(archetype as LauncherArchetype, rocket)
      expect(a).toEqual(b)
    },
  )
})

// ---------------------------------------------------------------------------
// 9. Integration with buildLauncher — derived dims drive the mesh
// ---------------------------------------------------------------------------

describe('deriveLauncherConfigForRocket — buildLauncher integration', () => {
  it('tube — larger rocket produces a longer tube mesh', () => {
    const smallRocket = makeRocket(1.0, 0.10)
    const largeRocket = makeRocket(5.0, 0.30)
    const smallCfg = deriveLauncherConfigForRocket('tube', smallRocket)
    const largeCfg = deriveLauncherConfigForRocket('tube', largeRocket)
    const small = buildLauncher('tube', smallCfg)
    const large = buildLauncher('tube', largeCfg)
    expect(large.metadata.total_height_m).toBeGreaterThan(
      small.metadata.total_height_m,
    )
  })

  it('silo — deeper for taller rockets', () => {
    const small = deriveLauncherConfigForRocket('silo', makeRocket(2.0, 0.30))
    const large = deriveLauncherConfigForRocket('silo', makeRocket(20.0, 1.50))
    expect(large.silo_depth_m).toBeGreaterThan(small.silo_depth_m as number)
  })

  it('regression — 5 m rocket no longer produces a 1 m default tube', () => {
    // The 2026-05-24 "تصميم تافه" bug. Asserts the helper actually
    // changes the launcher dimensions vs the empty-config default.
    const rocket = makeRocket(5.0, 0.30)
    const defaultBuilt = buildLauncher('tube', {})
    const scaledBuilt = buildLauncher(
      'tube',
      deriveLauncherConfigForRocket('tube', rocket),
    )
    // Default tube_length is 1.0 m, scaled should be ~5.25 m.
    expect(scaledBuilt.metadata.total_height_m).toBeGreaterThan(
      defaultBuilt.metadata.total_height_m * 3,
    )
  })
})

describe('representativeLauncherConfig — honest incompatible preview scale', () => {
  it('uses a compact Qabthah-class rail instead of a generic runway', () => {
    const cfg = representativeLauncherConfig('rail')
    expect(cfg.rail_length_m).toBe(1.6)
    expect(cfg.rail_effective_length_m).toBe(0.82)
  })

  it('preserves authored values while enforcing cross-field invariants', () => {
    const cfg = representativeLauncherConfig('rail', {
      rail_length_m: 2.1,
      rail_effective_length_m: 50,
      rail_friction_coefficient: 0.25,
    })
    expect(cfg.rail_length_m).toBe(2.1)
    expect(cfg.rail_effective_length_m).toBe(2.1)
    expect(cfg.rail_friction_coefficient).toBe(0.25)
  })

  it('is deterministic and covers every physical archetype', () => {
    for (const archetype of LAUNCHER_ARCHETYPES) {
      const a = representativeLauncherConfig(archetype)
      const b = representativeLauncherConfig(archetype)
      expect(a).toEqual(b)
      if (archetype !== 'free_body') expect(Object.keys(a).length).toBeGreaterThan(0)
    }
  })
})
