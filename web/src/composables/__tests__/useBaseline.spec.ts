// SPDX-License-Identifier: Apache-2.0
// web/src/composables/__tests__/useBaseline.spec.ts
//
// J-R7.34.1 — vitest unit suite for the Sandbox Baseline composable.
//
// Twelve contracts pinned (see SANDBOX_MODE_PLAN.md §9 J-R7.34.1):
//
//   1. cloneSource=null → baseline = null
//   2. cloneSource='Qabthah1' → fetches the canonical server draft seed
//   3. cloneSource change A→B → cache invalidates + re-fetches B's seed
//   4. fetch failure → baseline=null + error.value set + warning logged
//   5. the server seed preserves the 13+ VehicleDraft fields
//   6. baseline is deeply frozen (nested objects + arrays included)
//   7. concurrent useBaseline() calls dedupe (single server-seed call)
//   8. unmount → remount restores from cache (no second fetch)
//   9. signed draft → baseline still computed (read-only)
//  10. multiple cloneSource refs holding the same id share the cache
//  11. Rule #20 determinism: same cloneSource → bit-identical baseline
//  12. The handle stays scoped to VehicleDraft
//
// `useBaseline()` is exercised via `effectScope()` so the embedded
// `watch()` gets a tidy stop/cleanup lifecycle without needing a full
// Vue component mount.
//
// @req SR-DSN-SANDBOX-BASELINE-001 Rule #20 (determinism)
import {
  afterEach,
  beforeEach,
  describe,
  expect,
  it,
  vi,
  type MockInstance,
} from 'vitest'
import { effectScope, ref, type EffectScope, type Ref } from 'vue'
import { flushPromises } from '@vue/test-utils'

import {
  _resetBaselineCache,
  deepFreeze,
  useBaseline,
  type BaselineHandle,
} from '../useBaseline'
import { getCatalogVehicleDraftSeed } from '@/api/vehicles'
import { vehicleDraftFromSpec } from '@/composers/specToDraft'
import type { RocketSpec } from '@/types/rocket'
import { freshVehicleDraft, type VehicleDraft } from '@/types/vehicle'


// ─────────────────────────────────────────────────────────────────────
// Module mock: only the canonical server draft-seed read is intercepted.
// The composable must never invoke an independent browser YAML converter.
// ─────────────────────────────────────────────────────────────────────
vi.mock('@/api/vehicles', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/vehicles')>()
  return {
    ...actual,
    getCatalogVehicleDraftSeed: vi.fn(),
  }
})

// ─────────────────────────────────────────────────────────────────────
// Test fixtures
// ─────────────────────────────────────────────────────────────────────

/**
 * Build a minimal but valid `RocketSpec` that `vehicleDraftFromSpec`
 * can consume end-to-end. Keeps every field finite + plausible so the
 * 13-field round-trip test (#5) sees a non-trivial baseline.
 */
function makeStubSpec(
  id: string,
  overrides: Partial<RocketSpec> = {},
): RocketSpec {
  const ref_length_m = 1.094
  const ref_diameter_m = 0.13
  const radius = ref_diameter_m / 2
  return {
    id,
    name: id,
    mass_dry_kg: 11.8,
    propellant_mass_kg: 2.4,
    cg_dry_body_m: [0.6, 0, 0],
    cg_propellant_body_m: [0.65, 0, 0],
    inertia_dry_kgm2: [0.02, 0.4, 0.4],
    inertia_full_kgm2: [0.03, 0.5, 0.5],
    ref_diameter_m,
    ref_length_m,
    ref_area_m2: Math.PI * radius * radius,
    nozzle_exit_area_m2: 0.0008,
    wall_thickness_m: 0.002,
    config_type: 'X',
    fin_location: 'tail',
    num_stages: 1,
    nose: { type: 'ogive', length_m: 0.12, base_radius_m: radius },
    body: { length_m: ref_length_m - 0.12, radius_m: radius },
    tailFins: {
      count: 4,
      root_chord_m: 0.13,
      tip_chord_m: 0.06,
      span_m: 0.135,
      sweep_deg: 30,
      thickness_m: 0.004,
      position_from_tail_m: 0.13,
      roll_phase_rad: Math.PI / 4,
    },
    canardFins: null,
    midBodyFins: null,
    motor: {
      case_length_m: 0.4,
      case_radius_m: radius * 0.985,
      exit_radius_m: 0.016,
      throat_radius_m: 0.007,
      length_m: 0.078,
    },
    ...overrides,
  }
}

function makeStubDraft(id: string): VehicleDraft {
  return vehicleDraftFromSpec(makeStubSpec(id))
}

// ─────────────────────────────────────────────────────────────────────
// Lifecycle
// ─────────────────────────────────────────────────────────────────────
const mockedFetch = getCatalogVehicleDraftSeed as ReturnType<typeof vi.fn>

let activeScopes: EffectScope[] = []
let warnSpy: MockInstance<(...args: unknown[]) => void> | null = null

beforeEach(() => {
  _resetBaselineCache()
  mockedFetch.mockReset()
  activeScopes = []
  warnSpy = null
})

afterEach(() => {
  for (const scope of activeScopes) scope.stop()
  activeScopes = []
  if (warnSpy) {
    warnSpy.mockRestore()
    warnSpy = null
  }
})

/**
 * Spin up a fresh `EffectScope` (so the embedded `watch()` has a tidy
 * stop hook) and run `useBaseline(cloneSource)` inside it. The scope
 * is tracked + auto-stopped in `afterEach`.
 *
 * The parameter is typed as the 1-arg `Ref<string | null>` form to
 * match the composable signature exactly — Vue 3.5's `ref<T>(initial)`
 * returns a wider 2-arg `Ref<T, T | undefined>` (the setter input
 * permits `undefined`); the upcast is safe because the composable
 * only reads `.value`.
 */
function makeBaseline(cloneSource: Ref<string | null>): BaselineHandle {
  const scope = effectScope()
  activeScopes.push(scope)
  // The composable always returns a handle inside `scope.run()`; the
  // `!` is honest — `scope.run` returns `undefined` only when the
  // callback is `void`, which it isn't here.
  return scope.run(() => useBaseline(cloneSource))!
}

function silenceWarn(): void {
  warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
}

// ─────────────────────────────────────────────────────────────────────
// Tests
// ─────────────────────────────────────────────────────────────────────

describe('useBaseline — cloneSource=null (scratch authoring)', () => {
  it('test #1: yields baseline=null so every Sandbox surface auto-hides (Phase I, 2026-06-08)', async () => {
    // J-R7.RULE94.BLANK Phase I — scratch authoring has NO baseline.
    // Pre-Phase-I this returned `deepFreeze(freshVehicleDraft())` so
    // every non-empty field on the live draft surfaced as "modified"
    // and the "Reset all to baseline" button offered to delete the
    // operator's work. Post-fix `baseline.value === null` activates
    // the existing null-handling path in `useDraftDiff` (returns empty
    // modifiedPaths set → badges hide, panel hides, modal Reset button
    // disables). The operator's authoring is uninterrupted; the Sandbox
    // diff machinery only fires when there's a real baseline (a clone).
    const cloneSource = ref<string | null>(null)
    const { baseline, loading, error } = makeBaseline(cloneSource)
    await flushPromises()
    expect(baseline.value).toBeNull()
    expect(loading.value).toBe(false)
    expect(error.value).toBeNull()
    // No network — scratch authoring never hits the catalog.
    expect(mockedFetch).not.toHaveBeenCalled()
    // The pre-Phase-I helper `freshVehicleDraft` is still importable
    // (used elsewhere in the wizard); this assertion proves it is no
    // longer wired into the scratch-baseline path.
    expect(baseline.value).not.toEqual(freshVehicleDraft())
  })
})

describe('useBaseline — catalog clone path', () => {
  it('test #2: cloneSource="Qabthah1" fetches the canonical server seed', async () => {
    mockedFetch.mockResolvedValue(makeStubDraft('Qabthah1'))
    const cloneSource = ref<string | null>('Qabthah1')
    const { baseline, loading, error } = makeBaseline(cloneSource)
    // Watcher fires immediate=true — initial state observable here.
    expect(loading.value).toBe(true)
    await flushPromises()
    expect(loading.value).toBe(false)
    expect(error.value).toBeNull()
    expect(baseline.value).not.toBeNull()
    expect(baseline.value!.cloneSource).toBe('Qabthah1')
    expect(baseline.value!.source).toBe('clone')
    expect(baseline.value!.frame!.length_m).toBe(1.094)
    expect(baseline.value!.frame!.diameter_m).toBe(0.13)
    expect(mockedFetch).toHaveBeenCalledTimes(1)
    expect(mockedFetch).toHaveBeenCalledWith('Qabthah1')
  })

  it('test #3: cloneSource A→B invalidates and re-fetches (B reaches the network)', async () => {
    mockedFetch
      .mockResolvedValueOnce(makeStubDraft('Qabthah1'))
      .mockResolvedValueOnce(makeStubDraft('aim9_lite'))
    const cloneSource = ref<string | null>('Qabthah1')
    const handle = makeBaseline(cloneSource)
    await flushPromises()
    expect(handle.baseline.value!.cloneSource).toBe('Qabthah1')
    expect(mockedFetch).toHaveBeenCalledTimes(1)
    cloneSource.value = 'aim9_lite'
    await flushPromises()
    expect(handle.baseline.value!.cloneSource).toBe('aim9_lite')
    expect(mockedFetch).toHaveBeenCalledTimes(2)
    expect(mockedFetch).toHaveBeenNthCalledWith(2, 'aim9_lite')
  })
})

describe('useBaseline — Rule #13 fail-loud on fetch failure', () => {
  it('test #4: rejected fetch → baseline=null + error.value populated + warning emitted', async () => {
    silenceWarn()
    const boom = new Error('HTTP 404 — rocket not found')
    mockedFetch.mockRejectedValue(boom)
    const cloneSource = ref<string | null>('does_not_exist')
    const { baseline, loading, error } = makeBaseline(cloneSource)
    await flushPromises()
    expect(baseline.value).toBeNull()
    expect(error.value).toBe(boom)
    expect(loading.value).toBe(false)
    expect(warnSpy).toHaveBeenCalledTimes(1)
    const msg = String(warnSpy!.mock.calls[0][0])
    expect(msg).toContain('Rule #13')
    expect(msg).toContain('does_not_exist')
    expect(msg).toContain('hallucination')
  })
})

describe('useBaseline — canonical draft-seed fidelity', () => {
  it('test #5: derived draft populates the 13+ VehicleDraft fields the wizard owns', async () => {
    mockedFetch.mockResolvedValue(makeStubDraft('Qabthah1'))
    const cloneSource = ref<string | null>('Qabthah1')
    const { baseline } = makeBaseline(cloneSource)
    await flushPromises()
    const b = baseline.value!
    // Spot-check every top-level VehicleDraft key — the diff layer
    // (J-R7.34.2) traverses each of these.
    expect(b).toHaveProperty('name')
    expect(b).toHaveProperty('family')
    expect(b).toHaveProperty('source')
    expect(b).toHaveProperty('cloneSource')
    expect(b).toHaveProperty('missionClass')
    expect(b).toHaveProperty('frame')
    expect(b).toHaveProperty('stages')
    expect(b).toHaveProperty('components')
    expect(b).toHaveProperty('pyrotechnics')
    expect(b).toHaveProperty('seekerConfig')
    expect(b).toHaveProperty('payloadMassKg')
    expect(b).toHaveProperty('massProperties')
    expect(b).toHaveProperty('aerodynamics')
    expect(b).toHaveProperty('thermal')
    expect(b).toHaveProperty('createdAt')
    expect(b).toHaveProperty('lastEditedAt')
    // Concrete non-null fidelity assertions:
    expect(b.cloneSource).toBe('Qabthah1')
    expect(b.source).toBe('clone')
    expect(b.frame).not.toBeNull()
    expect(b.massProperties).not.toBeNull()
    expect(b.stages).toHaveLength(1)
  })
})

describe('useBaseline — deep freeze', () => {
  it('test #6: baseline + every nested object/array is frozen (no silent mutation)', async () => {
    mockedFetch.mockResolvedValue(makeStubDraft('Qabthah1'))
    const cloneSource = ref<string | null>('Qabthah1')
    const { baseline } = makeBaseline(cloneSource)
    await flushPromises()
    const b = baseline.value!
    expect(Object.isFrozen(b)).toBe(true)
    expect(Object.isFrozen(b.frame!)).toBe(true)
    expect(Object.isFrozen(b.stages)).toBe(true)
    expect(Object.isFrozen(b.stages[0]!)).toBe(true)
    expect(Object.isFrozen(b.massProperties!)).toBe(true)
    expect(Object.isFrozen(b.massProperties!.wet)).toBe(true)
    expect(Object.isFrozen(b.massProperties!.wet.inertia_kgm2)).toBe(true)
  })

  it('deepFreeze helper is exported and idempotent', () => {
    const obj = { a: 1, nested: { b: 2, arr: [3, 4] } }
    const frozen = deepFreeze(obj)
    expect(Object.isFrozen(frozen)).toBe(true)
    expect(Object.isFrozen(frozen.nested)).toBe(true)
    expect(Object.isFrozen(frozen.nested.arr)).toBe(true)
    // Re-freeze: same reference, no throw.
    expect(deepFreeze(frozen)).toBe(frozen)
  })
})

describe('useBaseline — dedupe + cache', () => {
  it('test #7: two concurrent useBaseline calls for the same id share one fetch', async () => {
    let resolveFetch: ((v: VehicleDraft) => void) | null = null
    mockedFetch.mockImplementation(
      () =>
        new Promise<VehicleDraft>((res) => {
          resolveFetch = res
        }),
    )
    const cs1 = ref<string | null>('Qabthah1')
    const cs2 = ref<string | null>('Qabthah1')
    const h1 = makeBaseline(cs1)
    const h2 = makeBaseline(cs2)
    // Both watchers fired immediately; both are awaiting the same
    // in-flight Promise.
    expect(mockedFetch).toHaveBeenCalledTimes(1)
    expect(h1.loading.value).toBe(true)
    expect(h2.loading.value).toBe(true)
    resolveFetch!(makeStubDraft('Qabthah1'))
    await flushPromises()
    expect(h1.baseline.value).not.toBeNull()
    expect(h2.baseline.value).not.toBeNull()
    // Cache + dedupe means the same frozen reference reaches both
    // handles (cheaper than deep-equal'ing).
    expect(h1.baseline.value).toBe(h2.baseline.value)
    expect(mockedFetch).toHaveBeenCalledTimes(1)
  })

  it('test #8: unmount → remount with the same id reads from cache (no second fetch)', async () => {
    mockedFetch.mockResolvedValue(makeStubDraft('Qabthah1'))
    // First "mount"
    const cs1 = ref<string | null>('Qabthah1')
    const scope1 = effectScope()
    activeScopes.push(scope1)
    const h1 = scope1.run(() => useBaseline(cs1))!
    await flushPromises()
    const firstBaseline = h1.baseline.value
    expect(mockedFetch).toHaveBeenCalledTimes(1)
    // "Unmount" — explicit stop simulates component teardown.
    scope1.stop()
    // Second "mount"
    const cs2 = ref<string | null>('Qabthah1')
    const h2 = makeBaseline(cs2)
    await flushPromises()
    expect(h2.baseline.value).toBe(firstBaseline)
    expect(mockedFetch).toHaveBeenCalledTimes(1)
  })

  it('test #10: distinct cloneSource ref instances holding the same id hit the same cache', async () => {
    mockedFetch.mockResolvedValue(makeStubDraft('Qabthah1'))
    // Simulates Library view + hand-typed bar both arriving at the
    // same catalog id via different draft mutation paths.
    const csLibrary = ref<string | null>('Qabthah1')
    const csHandTyped = ref<string | null>('Qabthah1')
    const hLib = makeBaseline(csLibrary)
    await flushPromises()
    const hType = makeBaseline(csHandTyped)
    await flushPromises()
    expect(hLib.baseline.value).toBe(hType.baseline.value)
    expect(mockedFetch).toHaveBeenCalledTimes(1)
  })
})

describe('useBaseline — signed draft compatibility', () => {
  it('test #9: signed draft still computes baseline (it is read-only by construction)', async () => {
    // The composable is agnostic to signing — it only depends on
    // `cloneSource`. Signed drafts mutate `signedAt`/`signedHash` on
    // the store but leave `cloneSource` intact, so the baseline stays
    // computable. This pins the contract so a future refactor does
    // not accidentally short-circuit baseline computation when the
    // draft is frozen at the server side.
    mockedFetch.mockResolvedValue(makeStubDraft('Qabthah1'))
    const cloneSource = ref<string | null>('Qabthah1')
    const { baseline, error } = makeBaseline(cloneSource)
    await flushPromises()
    expect(baseline.value).not.toBeNull()
    expect(error.value).toBeNull()
    // Baseline is frozen — cannot be tampered with even from a
    // signed-draft "rollback" flow.
    expect(Object.isFrozen(baseline.value)).toBe(true)
  })
})

describe('useBaseline — Rule #20 determinism', () => {
  it('test #11: same cloneSource returns bit-identical baseline across invocations', async () => {
    // The cache makes "bit-identical" the literal same object
    // reference — strictest form of Rule #20 determinism.
    mockedFetch.mockResolvedValue(makeStubDraft('Qabthah1'))
    const cs1 = ref<string | null>('Qabthah1')
    const h1 = makeBaseline(cs1)
    await flushPromises()
    const firstBaseline = h1.baseline.value
    const cs2 = ref<string | null>('Qabthah1')
    const h2 = makeBaseline(cs2)
    await flushPromises()
    const secondBaseline = h2.baseline.value
    expect(secondBaseline).toBe(firstBaseline)
    // Deep equality is implied by reference equality, but assert it
    // explicitly in case a future refactor breaks the cache: the
    // converter is deterministic on a deterministic spec, so
    // structural equality must hold either way.
    expect(secondBaseline).toEqual(firstBaseline)
  })
})

describe('useBaseline — scope boundary', () => {
  it('test #12: handle exposes the vehicle baseline only', () => {
    const cloneSource = ref<string | null>(null)
    const handle = makeBaseline(cloneSource)
    const keys = Object.keys(handle).sort()
    expect(keys).toEqual(['baseline', 'error', 'loading', 'refresh'])
    // Negative assertions document the scope contract: SimulationScenarioDraft has its
    // own composable and GNC recommendation application belongs to its store.
    expect(handle).not.toHaveProperty('missionBaseline')
    expect(handle).not.toHaveProperty('gncBaseline')
  })
})
