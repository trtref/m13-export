// SPDX-License-Identifier: Apache-2.0
// web/src/composables/__tests__/useMissionBaseline.spec.ts
//
// J-MIS.4.1 — vitest unit suite for the Mission Sandbox Baseline composable.
//
// Mirrors the VehicleDraft baseline contract but for `SimulationScenarioDraft`.
// Four contracts are pinned (the honesty matrix from
// `useMissionBaseline.ts`):
//
//   (a) cloneSource === null                 → frozen freshSimulationScenarioDraft()
//                                               (scratch, no network).
//   (b) id WITH recommended_mission          → baseline merges the verified
//                                               mission (regime / launch /
//                                               target) onto a fresh seed.
//   (c) id whose fetch resolves null         → frozen freshSimulationScenarioDraft() (the
//       (404 — no recommended mission)          rocket has NO verified mission:
//                                               a VALID state, NOT an error).
//   (d) fetch throws a REAL error (≠404)     → baseline null + error.value set
//                                               + warn (Rule #13 fail-loud).
//
// `useMissionBaseline()` is exercised via `effectScope()` so the embedded
// `watch()` gets a tidy stop/cleanup lifecycle without a full component mount.
//
// @req Rule #13 Rule #20 Rule #23 Rule #36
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
  _resetMissionBaselineCache,
  useMissionBaseline,
  type MissionBaselineHandle,
} from '../useMissionBaseline'
import { fetchRecommendedMission } from '@/api/rockets'
import { missionSpecToDraft } from '@/composers/missionSpecToDraft'
import {
  freshLaunchModeSpec,
  freshSimulationScenarioDraft,
  type RecommendedMission,
} from '@/types/simulationScenario'

// ─────────────────────────────────────────────────────────────────────
// Module mock: only `fetchRecommendedMission` is intercepted. The rest of
// `@/api/rockets` stays real so the composable's downstream call into
// `missionSpecToDraft` exercises the live converter — no test-double
// substitution at the SoT boundary (mirrors the GNC template).
// ─────────────────────────────────────────────────────────────────────
vi.mock('@/api/rockets', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/rockets')>()
  return {
    ...actual,
    fetchRecommendedMission: vi.fn(),
  }
})

// A complete, derived recommendation — every section populated so the merge is
// non-trivial. Shape mirrors the catalog `recommended_mission` (snake_case).
// `mode: 'ground'` exercises the legacy `launchMode = null` path. The catalog
// acceptance radius flows to `cep_m`; the physical `radius_m` remains unknown
// so an accuracy threshold cannot become a target-entry termination surface.
const SAMPLE_REC: RecommendedMission = {
  derived: true,
  derived_at: '2026-06-01T00:00:00Z',
  derived_by: 'mission_design_campaign',
  status: 'pass',
  archetype: 'M-B',
  regime: 'ballistic',
  target: { range_m: 12000, cross_m: 0, altitude_m: 0 },
  launch: { mode: 'ground', elevation_deg: 78, azimuth_deg: 95 },
  acceptance: {
    metric: 'miss_distance',
    miss_m: 3.2,
    success_radius_m: 5,
    within_envelope: true,
  },
}

// ─────────────────────────────────────────────────────────────────────
// Lifecycle
// ─────────────────────────────────────────────────────────────────────
const mockedFetch = fetchRecommendedMission as ReturnType<typeof vi.fn>

let activeScopes: EffectScope[] = []
let warnSpy: MockInstance<(...args: unknown[]) => void> | null = null

beforeEach(() => {
  _resetMissionBaselineCache()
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
 * Spin up a fresh `EffectScope` (so the embedded `watch()` has a tidy stop
 * hook) and run `useMissionBaseline(cloneSource)` inside it. The scope is
 * tracked + auto-stopped in `afterEach`.
 */
function makeBaseline(cloneSource: Ref<string | null>): MissionBaselineHandle {
  const scope = effectScope()
  activeScopes.push(scope)
  return scope.run(() => useMissionBaseline(cloneSource))!
}

function silenceWarn(): void {
  warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
}

// ─────────────────────────────────────────────────────────────────────
// (a) cloneSource === null → scratch authoring
// ─────────────────────────────────────────────────────────────────────
describe('useMissionBaseline — cloneSource=null (scratch authoring)', () => {
  it('yields a frozen freshSimulationScenarioDraft() — every authored field is "modified"', async () => {
    const cloneSource = ref<string | null>(null)
    const { baseline, loading, error } = makeBaseline(cloneSource)
    await flushPromises()
    expect(baseline.value).not.toBeNull()
    expect(baseline.value).toEqual(freshSimulationScenarioDraft())
    expect(Object.isFrozen(baseline.value)).toBe(true)
    expect(loading.value).toBe(false)
    expect(error.value).toBeNull()
    // No network — scratch authoring never hits the catalog.
    expect(mockedFetch).not.toHaveBeenCalled()
  })
})

// ─────────────────────────────────────────────────────────────────────
// (b) id WITH a recommended_mission → verified mission merged
// ─────────────────────────────────────────────────────────────────────
describe('useMissionBaseline — catalog recommended-mission path', () => {
  it('merges the recommended mission onto a fresh seed (frozen)', async () => {
    mockedFetch.mockResolvedValue(SAMPLE_REC)
    const cloneSource = ref<string | null>('Qabthah1')
    const { baseline, loading, error } = makeBaseline(cloneSource)
    // Watcher fires immediate=true — initial loading observable here.
    expect(loading.value).toBe(true)
    await flushPromises()
    expect(loading.value).toBe(false)
    expect(error.value).toBeNull()
    expect(baseline.value).not.toBeNull()
    const b = baseline.value!
    // Whole baseline = fresh seed with the live-converter fragment merged on
    // top (Rule #20 deterministic — recomputing the converter matches exactly).
    expect(b).toEqual({ ...freshSimulationScenarioDraft(), ...missionSpecToDraft(SAMPLE_REC) })
    // The recommendation's sections are carried through:
    expect(b.missionType).toBe('ballistic')
    expect(b.launchSetup).toEqual({
      elevation_deg: 78,
      azimuth_mode: 'manual',
      azimuth_deg: 95,
      aiming_azimuth_offset_deg: 0,
      window_start: null,
      window_end: null,
    })
    // `mode: 'ground'` ⇒ default-seeded LaunchModeSpec (mode='ground').
    // Pre-J-MIS-LAUNCHMODE-DIFF-SYMMETRY (2026-06-05) this was `null` as a
    // "legacy sentinel", but that asymmetry made the per-page diff panel
    // splat the WHOLE launchMode object as JSON on the operator's first
    // click (live draft materialised `freshLaunchModeSpec()`, baseline was
    // `null` → diff engine emitted ONE path = the whole 17-field object).
    // Both sides now share a full LaunchModeSpec → per-field diff only.
    // Wire-safe: dispatcher still sends `null` for ground+no-launcher.
    expect(b.launchMode).toEqual({ ...freshLaunchModeSpec(), mode: 'ground' })
    // ballistic admits 'stationary' ⇒ kept; acceptance seeds required CEP,
    // never the target's physical footprint.
    expect(b.targetType).toBe('stationary')
    expect(b.target).toMatchObject({ type: 'stationary', radius_m: 0, cep_m: 5 })
    // Untouched sections keep their fresh-seed values (honest "modified" base).
    expect(b.launchSite).toBeNull()
    expect(b.trajectory).toBeNull()
    expect(b.environment).toBeNull()
    // Frozen (deep) so consumers (diff layer) cannot mutate the baseline.
    expect(Object.isFrozen(b)).toBe(true)
    expect(Object.isFrozen(b.launchSetup!)).toBe(true)
    expect(Object.isFrozen(b.target!)).toBe(true)
    expect(mockedFetch).toHaveBeenCalledTimes(1)
    expect(mockedFetch).toHaveBeenCalledWith('Qabthah1')
  })
})

// ─────────────────────────────────────────────────────────────────────
// (b.bis) J-MIS-LAUNCHER-BASELINE-DEFAULT (2026-06-05) — launcher_type
// surfaces onto the baseline from the verified recommendation.
//
// User screenshot 2026-06-05: an operator clicking "Free body" (the
// rocket's actual catalog default for Qabthah1) on Page 2.3 generated a
// false-positive `launcher_type: <unset> → free_body` modification badge
// + a "Reset page" CTA. Root cause: the baseline composable did NOT
// receive launcher_type from the recommendation block (the Pydantic +
// TS shape didn't carry it), so the baseline always had `undefined` and
// any click on the rocket's actual default produced a diff. These tests
// pin the end-to-end behaviour at the composable boundary (the diff
// engine + Page 2.3 sit downstream and depend on this contract).
// ─────────────────────────────────────────────────────────────────────
describe('useMissionBaseline — launcher_type baseline seeding (J-MIS-LAUNCHER-BASELINE-DEFAULT)', () => {
  it('rec WITH launcher_type ⇒ baseline.launchMode.launcher_type matches', async () => {
    const recWithLauncher: RecommendedMission = {
      ...SAMPLE_REC,
      launch: { ...SAMPLE_REC.launch, launcher_type: 'free_body' },
    }
    mockedFetch.mockResolvedValue(recWithLauncher)
    const cloneSource = ref<string | null>('Qabthah1')
    const { baseline } = makeBaseline(cloneSource)
    await flushPromises()
    expect(baseline.value).not.toBeNull()
    expect(baseline.value!.launchMode).toEqual({
      ...freshLaunchModeSpec(),
      mode: 'ground',
      launcher_type: 'free_body',
    })
  })

  it('rec WITHOUT launcher_type ⇒ baseline.launchMode.launcher_type stays undefined (backward compat)', async () => {
    // Legacy YAMLs (pre-migration) carry no launcher_type. The baseline
    // shape must stay identical to the pre-fix behaviour so existing
    // wizards / tests are unaffected. The operator on such a rocket then
    // still sees the original `<unset> → free_body` diff badge (that's
    // the cost of an un-migrated rocket — the structural fix is in the
    // catalog data, not in a fallback). The MOCK_DEBT entry covers this
    // gap if more rockets land without re-running the migration.
    mockedFetch.mockResolvedValue(SAMPLE_REC)
    const cloneSource = ref<string | null>('legacy_rocket')
    const { baseline } = makeBaseline(cloneSource)
    await flushPromises()
    expect(baseline.value).not.toBeNull()
    expect(baseline.value!.launchMode!.launcher_type).toBeUndefined()
  })

  it('full screenshot reproduction — Qabthah1-like rec eliminates the false-positive diff', async () => {
    // End-to-end at the composable layer: feed a rec that mirrors the
    // post-migration Qabthah1 YAML, verify the baseline carries
    // launcher_type='free_body', then simulate the operator clicking
    // Free body on Page 2.3 and assert the live launchMode equals the
    // baseline launchMode (the diff engine's per-field comparator then
    // emits zero modifications — the bug closes).
    const qabthah1LikeRec: RecommendedMission = {
      derived: true,
      derived_at: '2026-06-05T07:05:47Z',
      derived_by: 'mission_design_campaign',
      status: 'pass',
      archetype: 'M-B',
      regime: 'ballistic',
      target: { range_m: 4627.5, cross_m: 0, altitude_m: 0 },
      launch: {
        mode: 'ground',
        elevation_deg: 35,
        azimuth_deg: 0,
        launcher_type: 'free_body',
      },
      acceptance: {
        metric: 'cep',
        miss_m: 4.28,
        success_radius_m: 100,
        within_envelope: true,
      },
    }
    mockedFetch.mockResolvedValue(qabthah1LikeRec)
    const cloneSource = ref<string | null>('Qabthah1')
    const { baseline } = makeBaseline(cloneSource)
    await flushPromises()
    const b = baseline.value!
    expect(b.launchMode!.launcher_type).toBe('free_body')
    // Live draft after the operator clicks Free body on Page 2.3.
    const liveAfterClick = { ...b.launchMode!, launcher_type: 'free_body' as const }
    // No diff: liveAfterClick.launcher_type === baseline.launchMode.launcher_type.
    expect(liveAfterClick).toEqual(b.launchMode)
  })
})

// ─────────────────────────────────────────────────────────────────────
// (c) id whose fetch resolves null (404 — no recommended mission)
// ─────────────────────────────────────────────────────────────────────
describe('useMissionBaseline — rocket has no recommended_mission (404 → null)', () => {
  it('falls back to a frozen freshSimulationScenarioDraft() with NO error (valid state)', async () => {
    // `fetchRecommendedMission` already collapses a 404 to a resolved null.
    mockedFetch.mockResolvedValue(null)
    const cloneSource = ref<string | null>('rocket_without_mission')
    const { baseline, loading, error } = makeBaseline(cloneSource)
    await flushPromises()
    expect(baseline.value).not.toBeNull()
    expect(baseline.value).toEqual(freshSimulationScenarioDraft())
    expect(Object.isFrozen(baseline.value)).toBe(true)
    // A missing recommendation is NOT a failure (Rule #36) — error stays null.
    expect(error.value).toBeNull()
    expect(loading.value).toBe(false)
    expect(mockedFetch).toHaveBeenCalledTimes(1)
  })
})

// ─────────────────────────────────────────────────────────────────────
// (d) real fetch error (≠ 404) → Rule #13 fail-loud
// ─────────────────────────────────────────────────────────────────────
describe('useMissionBaseline — Rule #13 fail-loud on real fetch failure', () => {
  it('rejected fetch → baseline=null + error.value populated + warning emitted', async () => {
    silenceWarn()
    const boom = new Error('HTTP 500 — server error')
    mockedFetch.mockRejectedValue(boom)
    const cloneSource = ref<string | null>('Qabthah1')
    const { baseline, loading, error } = makeBaseline(cloneSource)
    await flushPromises()
    expect(baseline.value).toBeNull()
    expect(error.value).toBe(boom)
    expect(loading.value).toBe(false)
    expect(warnSpy).toHaveBeenCalledTimes(1)
    const msg = String(warnSpy!.mock.calls[0][0])
    expect(msg).toContain('Rule #13')
    expect(msg).toContain('Qabthah1')
    expect(msg).toContain('hallucination')
  })
})

// ─────────────────────────────────────────────────────────────────────
// Cache + dedupe (mirrors the GNC / vehicle templates) — pins Rule #20
// determinism.
// ─────────────────────────────────────────────────────────────────────
describe('useMissionBaseline — cache + dedupe (Rule #20 determinism)', () => {
  it('two concurrent calls for the same id share one fetch + one frozen ref', async () => {
    let resolveFetch: ((v: RecommendedMission | null) => void) | null = null
    mockedFetch.mockImplementation(
      () =>
        new Promise<RecommendedMission | null>((res) => {
          resolveFetch = res
        }),
    )
    const cs1 = ref<string | null>('Qabthah1')
    const cs2 = ref<string | null>('Qabthah1')
    const h1 = makeBaseline(cs1)
    const h2 = makeBaseline(cs2)
    // Both watchers fired immediately; both await the same in-flight Promise.
    expect(mockedFetch).toHaveBeenCalledTimes(1)
    expect(h1.loading.value).toBe(true)
    expect(h2.loading.value).toBe(true)
    resolveFetch!(SAMPLE_REC)
    await flushPromises()
    expect(h1.baseline.value).not.toBeNull()
    // Cache + dedupe → the SAME frozen reference reaches both handles.
    expect(h1.baseline.value).toBe(h2.baseline.value)
    expect(mockedFetch).toHaveBeenCalledTimes(1)
  })

  it('same id across separate invocations returns the bit-identical baseline', async () => {
    mockedFetch.mockResolvedValue(SAMPLE_REC)
    const cs1 = ref<string | null>('Qabthah1')
    const h1 = makeBaseline(cs1)
    await flushPromises()
    const first = h1.baseline.value
    const cs2 = ref<string | null>('Qabthah1')
    const h2 = makeBaseline(cs2)
    await flushPromises()
    expect(h2.baseline.value).toBe(first) // cache → same reference
    expect(h2.baseline.value).toEqual(first)
    expect(mockedFetch).toHaveBeenCalledTimes(1) // second read served from cache
  })
})
