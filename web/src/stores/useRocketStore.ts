// @req SR-UX-050
/**
 * Phase 11.4.3 — Pinia store for the server-side rocket catalog.
 *
 * Backs every read against the FastAPI ``/api/rockets/*`` endpoints (no
 * client-side YAML parsing). Lazy-loads ``RocketProperties`` blocks per id
 * so a multi-rocket UI doesn't fan out N requests on first paint.
 *
 * Consumers landing in J-11.4.5 (defleet pages):
 *   - Stage 1 vehicle wizard
 *   - HomeView hero composer
 *   - RocketLibraryView grid
 *   - GCS live preview (was CinemaPane until J-GCS.LIVE-HORIZON 2026-06-05;
 *     the live view now uses a 2D AttitudeHorizon that needs no rocket
 *     spec — kept as a known-future-consumer pending PostFlight Cinema)
 *
 * The wizard pages currently call ``fetchRocketSpec`` directly against
 * ``/data/rocket_models/<id>/rocket_properties.yaml``; that path stays alive
 * until those pages migrate onto this store (out of scope for J-11.4.3).
 */
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import {
  fetchRocketProperties,
  fetchRockets,
  type RocketKind,
  type RocketProperties,
  type RocketSummary,
} from '@/api/rockets'

export const useRocketStore = defineStore('rocket', () => {
  // ── State ────────────────────────────────────────────────────────────────
  const rockets = ref<RocketSummary[]>([])
  const propertiesById = ref<Record<string, RocketProperties>>({})
  const selectedId = ref<string | null>(null)

  const loading = ref<boolean>(false)
  const propertiesLoading = ref<Record<string, boolean>>({})
  const error = ref<string | null>(null)

  /** Has the catalog been fetched at least once? */
  const loaded = ref<boolean>(false)

  // ── Actions ──────────────────────────────────────────────────────────────

  /**
   * Load the full catalog. Returns the cached list when one is already in
   * memory unless ``force`` is set. ``error`` is cleared on every attempt and
   * populated on failure so views can render an inline retry affordance.
   */
  async function loadRockets(force = false): Promise<RocketSummary[]> {
    if (!force && loaded.value && rockets.value.length > 0) {
      return rockets.value
    }
    loading.value = true
    error.value = null
    try {
      rockets.value = await fetchRockets()
      loaded.value = true
      return rockets.value
    } catch (e) {
      error.value = e instanceof Error ? e.message : String(e)
      throw e
    } finally {
      loading.value = false
    }
  }

  /**
   * Set the active rocket id. The actual ``RocketProperties`` block is loaded
   * lazily by ``propertiesFor`` — this action only updates selection state so
   * pickers/highlights react synchronously.
   */
  function select(id: string | null): void {
    selectedId.value = id
  }

  /**
   * Lazy fetch + cache the full ``RocketProperties`` block for one rocket.
   *
   * Subsequent calls return the memoised value without hitting the network.
   * Errors propagate so callers can show a per-card error state without
   * polluting the global ``error`` ref (which is reserved for catalog-level
   * failures).
   *
   * J-FIX-FAMILY-AS-ID (2026-06-04) — Defense-in-depth against the
   * family-as-id confusion (Rule #36 fabricated input). The 5 callers
   * across the wizard pre-fix used `?? 'single_stage_tactical'` as the
   * fallback for a blank draft; that string is a FAMILY alias the server
   * understands only as a `/api/runs` preset, NOT as a rocket id. Every
   * blank-draft mount turned into a silent `404` here. The callers were
   * cleaned up to fall back to `null`, but we also enforce the contract
   * here: a request for an id that is NOT in the loaded catalog is
   * REJECTED before the network round-trip. Throws a clear error so a
   * caller that bypassed its own null-guard gets Rule #13 fail-loud
   * (caller's `.catch()` already swallows it for the legitimate
   * "catalog still loading" race). Returns `null` instead of throwing
   * when the catalog has not yet been fetched at all — that path is
   * legitimate (the watchEffects fire on first mount before `ensureLoaded`
   * resolves; the next reactive tick after the catalog lands will retry).
   */
  async function propertiesFor(id: string): Promise<RocketProperties | null> {
    if (!id) return null
    const cached = propertiesById.value[id]
    if (cached) return cached
    // Defense-in-depth: when the catalog HAS been loaded but `id` is not
    // a known rocket, fail loud so the offending caller surfaces in
    // tests / the operator's console instead of issuing a silent 404
    // against an endpoint that cannot resolve a family alias to a
    // rocket. Pre-load (catalog never fetched, `loaded === false`) we
    // simply pass through — the server's own 404 is still the right
    // signal for an outright bad id.
    if (loaded.value && !rockets.value.some((r) => r.id === id)) {
      throw new Error(
        `useRocketStore.propertiesFor: '${id}' is not a known rocket id. `
        + 'This usually means a wizard caller fell back to a family alias '
        + "(e.g. 'single_stage_tactical') instead of a real rocket id. "
        + 'Pass a real catalog id, or null to skip the fetch. See '
        + 'AGENTS.md Rule #36 + J-FIX-FAMILY-AS-ID.',
      )
    }
    propertiesLoading.value[id] = true
    try {
      const props = await fetchRocketProperties(id)
      propertiesById.value[id] = props
      return props
    } finally {
      propertiesLoading.value[id] = false
    }
  }

  /** Reset every cache + clear selection. Useful between e2e test runs. */
  function reset(): void {
    rockets.value = []
    propertiesById.value = {}
    propertiesLoading.value = {}
    selectedId.value = null
    error.value = null
    loaded.value = false
  }

  /**
   * Lazy bootstrap. Idempotent — multiple concurrent callers share one fetch
   * via the cached ``loaded`` flag. Used by views that need a default rocket
   * id without forcing every caller to manage the load lifecycle themselves.
   */
  async function ensureLoaded(): Promise<RocketSummary[]> {
    if (loaded.value && rockets.value.length > 0) return rockets.value
    return loadRockets()
  }

  // ── Getters ──────────────────────────────────────────────────────────────

  /** ``RocketSummary`` for the currently-selected id, or ``null``. */
  const selectedRocket = computed<RocketSummary | null>(() => {
    if (!selectedId.value) return null
    return rockets.value.find((r) => r.id === selectedId.value) ?? null
  })

  /** Filter helper — returns rockets matching ``kind`` (single/multi). */
  const byKind = computed(() => (kind: RocketKind): RocketSummary[] => {
    return rockets.value.filter((r) => r.kind === kind)
  })

  /** Convenience: cached ``RocketProperties`` for the active selection. */
  const selectedProperties = computed<RocketProperties | null>(() => {
    if (!selectedId.value) return null
    return propertiesById.value[selectedId.value] ?? null
  })

  /**
   * J-11.4.5 — fleet-aware default rocket id (replaces hardcoded ``'Qabthah1'``).
   *
   * Resolution order:
   *   1. ``selectedId`` if the operator already picked one
   *   2. First ``single_stage`` rocket in catalog order (simpler defaults for
   *      new flights — most demos start with a single-stage tactical model)
   *   3. First rocket of any kind
   *   4. ``null`` when the catalog is empty (caller must guard)
   *
   * Always call ``ensureLoaded()`` first; the getter never triggers a fetch
   * on its own to keep the wire-protocol explicit.
   */
  const defaultRocketId = computed<string | null>(() => {
    if (selectedId.value) return selectedId.value
    if (rockets.value.length === 0) return null
    const single = rockets.value.find((r) => r.kind === 'single_stage')
    return (single ?? rockets.value[0]).id
  })

  /** ``RocketSummary`` for ``defaultRocketId``, or ``null``. */
  const defaultRocket = computed<RocketSummary | null>(() => {
    const id = defaultRocketId.value
    if (!id) return null
    return rockets.value.find((r) => r.id === id) ?? null
  })

  return {
    // state
    rockets,
    propertiesById,
    selectedId,
    loading,
    propertiesLoading,
    error,
    loaded,
    // actions
    loadRockets,
    ensureLoaded,
    select,
    propertiesFor,
    reset,
    // getters
    selectedRocket,
    byKind,
    selectedProperties,
    defaultRocketId,
    defaultRocket,
  }
})
