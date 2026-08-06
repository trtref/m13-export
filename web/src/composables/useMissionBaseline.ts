// SPDX-License-Identifier: Apache-2.0
// web/src/composables/useMissionBaseline.ts
//
// Sandbox Mode — Mission Baseline Snapshot Composable (J-MIS.4.1).
//
// The SimulationScenarioDraft companion to `useBaseline.ts` (the VehicleDraft template).
// It surfaces a frozen
// baseline `SimulationScenarioDraft` derived from the wizard's `cloneSource` so the
// SHARED per-field diff layer (`useDraftDiff`, generalised in J-GNC.3.1) can
// flag every modification + offer per-field revert on the Stage 2 pages. The
// baseline lives entirely client-side — no schema bump, no wire change —
// exactly like the vehicle baseline.
//
// Single-source-of-truth: the per-rocket verified mission saved in the catalog
// (`rocket_properties.yaml::recommended_mission`, fetched via
// `fetchRecommendedMission`) is mapped through the `missionSpecToDraft`
// converter (Rule #23 — the same converter the mission "apply recommended"
// path uses), merged onto a `freshSimulationScenarioDraft()` seed, then `deepFreeze`d
// (the SAME helper the vehicle baseline uses — re-exported from
// `./useBaseline`, Rule #23) and cached by `cloneSource` id. Same id always
// returns the same frozen object reference → a clean Rule #20 determinism
// guarantee.
//
// Honesty matrix (Rule #36 — never fabricate, never launder a failure):
//   * cloneSource === null             → frozen `freshSimulationScenarioDraft()` (scratch
//                                         authoring; every authored field is
//                                         "modified").
//   * id, NO recommended_mission (404) → frozen `freshSimulationScenarioDraft()` (the
//                                         rocket has no verified mission — a
//                                         VALID state, not an error; every
//                                         authored field is honestly "modified"
//                                         against scratch).
//   * id WITH recommended_mission      → frozen merge of the verified mission
//                                         onto a fresh seed (only fields the
//                                         operator diverged from show as
//                                         "modified").
//   * real fetch failure (≠ 404)       → baseline = null + error.value set +
//                                         warn (Rule #13 fail-loud — the diff
//                                         UI MUST hide badges while error is
//                                         set, else every field renders
//                                         "modified", the F19 hallucination).
//
// Scope: this composable handles **SimulationScenarioDraft only**; the VehicleDraft
// baseline lives in `useBaseline.ts`.
//
// @req SR-DSN-SANDBOX-BASELINE-001 Rule #13 Rule #20 Rule #23 Rule #36
import { ref, shallowRef, watch, type Ref } from 'vue'
import { fetchRecommendedMission } from '@/api/rockets'
import { missionSpecToDraft } from '@/composers/missionSpecToDraft'
import {
  freshSimulationScenarioDraft,
  reconcileSimulationScenarioDraft,
  type SimulationScenarioDraft,
} from '@/types/simulationScenario'
// Rule #23 — reuse the vehicle baseline's deep-freeze (one definition, three
// callers) instead of cloning the recursive freezer. `useBaseline` carries no
// VehicleDraft-specific side effects at import time, so importing the helper
// from it introduces no coupling beyond the shared utility.
import { deepFreeze } from './useBaseline'

/**
 * Public handle returned by `useMissionBaseline`. Mirrors `BaselineHandle`
 * (vehicle) field-for-field — the same shape lets Stage 2 reuse the baseline
 * lifecycle contract
 * (Rule #23).
 */
export interface MissionBaselineHandle {
  /**
   * The frozen mission baseline.
   *
   * - `null` while a fetch is in flight (loading) or after a real fetch
   *   failure (consumer UI MUST hide diff badges when null; otherwise every
   *   field on the live draft would render as "modified" — F19 hazard).
   * - `freshSimulationScenarioDraft()` (frozen) when `cloneSource === null` (scratch) OR
   *   when the rocket has no `recommended_mission` block (404 — a valid state).
   * - The catalog-derived `SimulationScenarioDraft` (frozen) when `cloneSource` resolves
   *   to a catalog id whose YAML carries a verified mission.
   */
  baseline: Ref<Readonly<SimulationScenarioDraft> | null>
  /** True while the recommended-mission is being fetched + converted. */
  loading: Ref<boolean>
  /**
   * Non-null when the most recent fetch failed with a REAL error (≠ 404).
   * The UI must hide the baseline-diff badges while this is set.
   */
  error: Ref<Error | null>
  /**
   * Force a re-fetch (clears the cache entry for the current `cloneSource`
   * then re-runs `load`).
   */
  refresh(): Promise<void>
}

// ─────────────────────────────────────────────────────────────────────
// Module-level cache + in-flight dedupe map (singletons by design) —
// identical lifecycle to `useBaseline`. Catalog
// recommendations are immutable at runtime (the YAML on disk does not mutate
// during a session), so the cache lives until full page reload. `_inflight`
// deduplicates concurrent calls so a 2x-mount sequence fires the network only
// once.
// ─────────────────────────────────────────────────────────────────────
const _cache = new Map<string /* cloneSource id */, Readonly<SimulationScenarioDraft>>()
const _inflight = new Map<string, Promise<Readonly<SimulationScenarioDraft>>>()

/**
 * Test-only cache invalidation hook. Production code never calls this;
 * `beforeEach(() => _resetMissionBaselineCache())` is the standard test guard
 * so cache state from one test never bleeds into another.
 */
export function _resetMissionBaselineCache(): void {
  _cache.clear()
  _inflight.clear()
}

/**
 * Compute or retrieve a baseline mission draft for the given `cloneSource` id.
 *
 * Reactive: the `cloneSource` ref is watched (`immediate: true`); mutating
 * `.value` re-runs `load()` with the new id. The cache makes repeated
 * invocations for the same id O(1) and deterministic.
 *
 * @param cloneSource reactive rocket id (e.g.
 *   `computed(() => useVehicleStore().draft.cloneSource ?? null)`)
 * @returns           handle with `baseline`, `loading`, `error`, `refresh`
 */
export function useMissionBaseline(
  cloneSource: Ref<string | null>,
): MissionBaselineHandle {
  // `shallowRef` because the baseline is a frozen object — Vue's deep
  // reactivity would walk every nested field on every `.value` read, which is
  // wasted work since the object cannot mutate by design.
  const baseline = shallowRef<Readonly<SimulationScenarioDraft> | null>(null)
  const loading = ref(false)
  const error = ref<Error | null>(null)

  /**
   * Fetch (or return cached) baseline for a catalog id. Concurrent calls for
   * the same id share a single in-flight Promise — exactly one network
   * round-trip per id per session.
   */
  async function _fetchAndCache(id: string): Promise<Readonly<SimulationScenarioDraft>> {
    const cached = _cache.get(id)
    if (cached !== undefined) return cached
    const existing = _inflight.get(id)
    if (existing !== undefined) return existing
    const task = (async () => {
      const rec = await fetchRecommendedMission(id)
      // rec === null → the rocket has NO verified mission (404). That is a
      // valid "scratch" baseline (Rule #36 — do not fabricate a mission the
      // catalog never supplied); every authored field then surfaces honestly
      // as "modified". rec present → merge the verified mission onto a fresh
      // seed via the same converter the apply-recommended path uses (Rule #23).
      const draft: SimulationScenarioDraft =
        rec === null
          ? freshSimulationScenarioDraft()
          : reconcileSimulationScenarioDraft({
              ...freshSimulationScenarioDraft(),
              ...missionSpecToDraft(rec),
            })
      // Deep-freeze so consumers cannot mutate the baseline.
      const frozen = deepFreeze(draft)
      _cache.set(id, frozen)
      return frozen
    })()
    _inflight.set(id, task)
    try {
      return await task
    } finally {
      _inflight.delete(id)
    }
  }

  async function _load(id: string | null): Promise<void> {
    if (id === null) {
      // Scratch-authoring path — baseline is the empty draft; every non-empty
      // field on the live draft surfaces as "modified". No network.
      baseline.value = deepFreeze(freshSimulationScenarioDraft())
      loading.value = false
      error.value = null
      return
    }
    loading.value = true
    error.value = null
    try {
      baseline.value = await _fetchAndCache(id)
    } catch (err) {
      const e = err instanceof Error ? err : new Error(String(err))
      // Rule #13 fail-loud — the UI consumer reads `error.value`; the console
      // warn is defence-in-depth so a developer sees the failure during local
      // dev / Playwright debugging. NOTE: a 404 (rocket has no recommended
      // mission) is NOT a failure — `fetchRecommendedMission` already collapses
      // it to a resolved `null`, so reaching this catch means a REAL error
      // (500, network, malformed body).
      //
      // TODO(team): J-R7.33.x — switch to the web-side `StructuredLogger`
      // (event_type=MISSION_BASELINE_FETCH_FAILED, payload={ cloneSource: id,
      // cause: e.message }) once Rule #33 observability lands on the frontend.
      console.warn(
        `[useMissionBaseline] Rule #13 fail-loud — recommended-mission ` +
          `baseline fetch failed for "${id}"; baseline.value=null. The ` +
          `diff-badge UI MUST hide while error.value is set, otherwise every ` +
          `field on the live mission draft renders as "modified" (F19 ` +
          `hallucination). cause=${e.message}`,
      )
      baseline.value = null
      error.value = e
    } finally {
      loading.value = false
    }
  }

  async function refresh(): Promise<void> {
    const id = cloneSource.value
    if (id !== null) {
      _cache.delete(id)
      _inflight.delete(id)
    }
    await _load(id)
  }

  // `immediate: true` so the first watcher fire is the initial load — the
  // consumer doesn't have to call any kick-off function.
  watch(
    cloneSource,
    (id) => {
      void _load(id)
    },
    { immediate: true },
  )

  return { baseline, loading, error, refresh }
}
