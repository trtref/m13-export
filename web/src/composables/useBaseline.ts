// SPDX-License-Identifier: Apache-2.0
// web/src/composables/useBaseline.ts
//
// Sandbox Mode — Baseline Snapshot Composable (J-R7.34.1, Wave A1).
//
// Surfaces a frozen baseline `VehicleDraft` derived from the wizard's
// `cloneSource` so the per-field diff layer (J-R7.34.2) can flag every
// modification + offer per-field revert.
//
// Single-source-of-truth: the server returns the exact `VehicleDraft` seed
// used by `POST /api/vehicles/fork`; this composable only freezes and caches
// it. Same id always returns the same frozen object reference, which gives
// the test layer a clean Rule #20 determinism guarantee (test #11).
//
// Scope (Rule #11 honesty): this composable handles **VehicleDraft only**.
// SimulationScenarioDraft uses the separate `useMissionBaseline` composable.
//
// @req SR-DSN-SANDBOX-BASELINE-001 Rule #20 (deterministic derivation)
// @req Rule #13 (fail-loud — fetch failure surfaces error.value + warn log,
//      never silent "everything modified" hallucination)
import { ref, shallowRef, watch, type Ref } from 'vue'
import { getCatalogVehicleDraftSeed } from '@/api/vehicles'
import { type VehicleDraft } from '@/types/vehicle'

/**
 * Public handle returned by `useBaseline`. All three reactive fields
 * are read-only from the consumer's perspective; mutation is performed
 * exclusively by the internal `load()` step that reacts to `cloneSource`
 * changes.
 */
export interface BaselineHandle {
  /**
   * The frozen baseline.
   *
   * - `null` while a fetch is in flight (loading) or after a fetch
   *   failure (consumer UI MUST hide diff badges when null; otherwise
   *   every field on the live draft would render as "modified" — the
   *   F19 reusability-debt hazard reframed for UX).
   * - `null` when `cloneSource === null` (scratch authoring) — there
   *   is no baseline to diff against; the operator's input IS the
   *   design. Every Sandbox surface (badges + per-page panel + wizard-
   *   header chip + diff modal Reset button) auto-hides via the same
   *   null-handling path that protects against fetch failures. Founded
   *   in J-R7.RULE94.BLANK Phase I (2026-06-08) after the operator
   *   reported the Sandbox UI was offering to delete the design they
   *   were actively authoring.
   * - The catalog-derived `VehicleDraft` (frozen) when `cloneSource`
   *   resolves to a catalog id.
   */
  baseline: Ref<Readonly<VehicleDraft> | null>
  /** True while the canonical catalog draft seed is being fetched. */
  loading: Ref<boolean>
  /**
   * Non-null when the most recent fetch failed (the UI must hide the
   * baseline-diff badges; see `baseline` field comment above).
   */
  error: Ref<Error | null>
  /**
   * Force a re-fetch (clears the cache entry for the current
   * `cloneSource` then re-runs `load`). Useful for "Reload catalog"
   * actions added in future waves.
   */
  refresh(): Promise<void>
}

// ─────────────────────────────────────────────────────────────────────
// Module-level cache + in-flight dedupe map (singletons by design).
//
// Catalog draft seeds are immutable at runtime (Rule #6 source-set + Rule #14
// schema parity guarantee the catalog does not mutate during a session).
// The cache therefore lives until full page reload — which is
// exactly the "server restart blows in-memory cache" semantics called
// out in the plan §4 D1.
//
// `_inflight` deduplicates concurrent calls so a 2x-mount sequence
// (router transition, dev HMR) fires the network only once.
// ─────────────────────────────────────────────────────────────────────
const _cache = new Map<string /* cloneSource id */, Readonly<VehicleDraft>>()
const _inflight = new Map<string, Promise<Readonly<VehicleDraft>>>()

/**
 * Test-only cache invalidation hook. Production code never calls this;
 * `beforeEach(() => _resetBaselineCache())` is the standard test guard
 * so cache state from one test never bleeds into another.
 */
export function _resetBaselineCache(): void {
  _cache.clear()
  _inflight.clear()
}

/**
 * Recursively `Object.freeze` an object + every nested object / array.
 *
 * Why deep + recursive (vs. shallow `Object.freeze`): a `VehicleDraft`
 * carries nested structs (`frame`, `massProperties.{wet,dry}`,
 * `stages[i].canardGeom`) and arrays (`stages`, inertia tensors). A
 * shallow freeze would still let a consumer mutate `baseline.frame.length_m`
 * silently, which would defeat the entire point (per-field diff badges
 * would lie about what "baseline" means after such a mutation).
 *
 * Idempotent — already-frozen subtrees short-circuit, so re-freezing a
 * cached baseline is free.
 *
 * @param obj  any value (primitives + already-frozen objects pass through)
 * @returns    the same reference, deep-frozen
 */
export function deepFreeze<T>(obj: T): Readonly<T> {
  if (obj === null || obj === undefined) return obj
  if (typeof obj !== 'object') return obj
  if (Object.isFrozen(obj)) return obj
  for (const key of Object.keys(obj as Record<string, unknown>)) {
    const value = (obj as Record<string, unknown>)[key]
    if (value !== null && typeof value === 'object' && !Object.isFrozen(value)) {
      deepFreeze(value)
    }
  }
  return Object.freeze(obj)
}

/**
 * Compute or retrieve a baseline draft for the given `cloneSource` id.
 *
 * Behaviour matrix (post-J-R7.RULE94.BLANK Phase I, 2026-06-08):
 *
 * | cloneSource | baseline.value           | notes                         |
 * |-------------|--------------------------|-------------------------------|
 * | `null`      | `null`                   | scratch authoring; NO baseline → diff handle returns empty set + every Sandbox surface auto-hides (Rule #94 condition #5 — mental model alignment) |
 * | `'<id>'`    | catalog-derived, frozen  | fetched from the server's canonical fork seed |
 * | fetch fails | `null` + `error.value`   | UI must hide diff badges (see `baseline` field comment) |
 *
 * Phase I founding context (J-R7.RULE94.BLANK Phase I, 2026-06-08): the
 * user observed «لماذا تبقى هذه التحذيرات ويريدني ان اعيده الى البيس
 * لاين ؟» while authoring a brand-new rocket — the `<WizardDiffModal>`
 * said "12 modifications from baseline" + offered a "Reset all to
 * baseline" button that would have deleted every authoring step. The
 * pre-Phase-I `baseline = freshVehicleDraft()` mapping was semantically
 * dishonest for scratch authoring: scratch has NO baseline to revert to;
 * the operator's input IS the design. Sandbox Mode (R7.34) was designed
 * for the clone-and-modify flow (baseline = the catalog rocket, every
 * delta is a deliberate modification the operator can review + revert).
 * Reusing it for scratch authoring trapped the operator inside a Reset
 * button that meant «delete everything you wrote».
 *
 * Post-fix: `baseline.value === null` for scratch authoring. The diff
 * handle reads `if (c === null || b === null) return new Set()` and
 * returns 0 modified paths → `<ModifiedBadge>` v-if hides + the
 * per-page `<PageDiffPanel>` `v-if="ignored || hasModifications"` hides
 * + the wizard-header chip "(modified)" hides + the `<WizardDiffModal>`
 * shows the empty-state branch + the "Reset all to baseline" footer is
 * `disabled` (totalCount === 0). The operator's authoring is uninterrupted
 * — every Sandbox surface only fires when there's a real baseline to
 * compare against.
 *
 * Reactive: the `cloneSource` ref is watched; mutating `.value` re-runs
 * `load()` with the new id (`immediate: true` so the first call also
 * triggers it). The cache makes repeated invocations for the same id
 * O(1) and deterministic.
 *
 * @param cloneSource reactive id (e.g. `toRef(() => draft.value.cloneSource)`)
 * @returns           handle with `baseline`, `loading`, `error`, `refresh`
 */
export function useBaseline(cloneSource: Ref<string | null>): BaselineHandle {
  // `shallowRef` because the baseline is a frozen object — Vue's deep
  // reactivity would walk every nested field on every `.value` read,
  // which is wasted work since the object cannot mutate by design.
  const baseline = shallowRef<Readonly<VehicleDraft> | null>(null)
  const loading = ref(false)
  const error = ref<Error | null>(null)

  /**
   * Fetch (or return cached) baseline for a catalog id. Concurrent calls
   * for the same id share a single in-flight Promise — exactly one
   * network round-trip per id per session.
   */
  async function _fetchAndCache(id: string): Promise<Readonly<VehicleDraft>> {
    const cached = _cache.get(id)
    if (cached !== undefined) return cached
    const existing = _inflight.get(id)
    if (existing !== undefined) return existing
    const task = (async () => {
      // The server calls the same `_catalog_rocket_draft_seed` function here
      // and in POST /vehicles/fork. No browser-side catalog adapter is
      // allowed to compete with that physical projection.
      const draft = await getCatalogVehicleDraftSeed(id)
      // Deep-freeze the result so consumers cannot mutate the baseline.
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
      // J-R7.RULE94.BLANK Phase I (2026-06-08) — scratch authoring has
      // NO baseline. The pre-Phase-I `baseline = deepFreeze(freshVehicleDraft())`
      // mapping flagged every authoring step as a "modification from
      // baseline" and offered a "Reset all to baseline" button that
      // would have deleted the operator's work. Sandbox Mode (R7.34) is
      // designed for clone-and-modify flows where the operator wants to
      // see + revert deltas against a known reference. For scratch
      // authoring the operator's input IS the design — there's nothing
      // to revert to.
      //
      // Setting `baseline.value = null` activates the existing null-handling
      // paths in `useDraftDiff` (returns empty modifiedPaths set) which
      // hides every Sandbox surface (badges + per-page panel + wizard-
      // header chip + diff modal's "Reset all" button auto-disables) until
      // the operator clones a library rocket. Rule #94 condition #5
      // (mental model alignment) and Rule #15 root-cause closure for the
      // operator-trap pattern.
      baseline.value = null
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
      // Rule #13 fail-loud — the UI consumer reads `error.value`; the
      // console warn is a defence-in-depth so a developer sees the
      // failure during local dev / Playwright debugging.
      //
      // TODO(team): J-R7.33.x — switch this to the web-side
      // `StructuredLogger` (event_type=BASELINE_FETCH_FAILED,
      // payload={ cloneSource: id, cause: e.message }) once Rule #33
      // observability infrastructure lands on the frontend.
      console.warn(
        `[useBaseline] Rule #13 fail-loud — catalog baseline fetch failed for ` +
          `"${id}"; baseline.value=null. The diff-badge UI MUST hide while ` +
          `error.value is set, otherwise every field on the live draft renders ` +
          `as "modified" (F19 hallucination). cause=${e.message}`,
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

  // `immediate: true` so the first watcher fire is the initial load —
  // the consumer doesn't have to call any kick-off function.
  watch(
    cloneSource,
    (id) => {
      void _load(id)
    },
    { immediate: true },
  )

  return { baseline, loading, error, refresh }
}
