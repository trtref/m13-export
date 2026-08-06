/**
 * MDB store (J-R3.15.9) — Pinia cache for the read-only MDB catalog.
 *
 * The MDB ships **frozen at codegen time** (SHA-256 lives in the catalog
 * itself), so a single fetch per session is enough; we don't poll. The
 * store exposes:
 *
 *   • `health`      — schema sha + version + counts
 *   • `parameters`  — all parameters (sorted, fetched once)
 *   • `commands`    — all commands (sorted, fetched once)
 *   • `algorithms`  — all algorithms (sorted, fetched once)
 *   • `categories`  — distinct category strings (derived)
 *
 * Per `.windsurfrules` Rule #1 (Backend-First) we never seed local data:
 * if the backend hasn't replied yet, the lists are empty and the view
 * shows a spinner.
 */
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import {
  type AlgorithmAvailability,
  type AlgorithmKind,
  type AlgorithmMeta,
  type CommandMeta,
  type ComponentKind,
  type ComponentMeta,
  type Dal,
  type MdbHealth,
  type ParameterMeta,
  getHealth,
  listAlgorithms,
  listCategories,
  listCommands,
  listComponents,
  listParameters,
} from '@/api/mdb'

export type MdbTab = 'parameters' | 'commands' | 'algorithms' | 'components'

/**
 * UI filter state kept on the store so navigating away and back
 * preserves the user's narrowing. All filter fields are optional —
 * undefined means "no filter for this dimension".
 */
export interface MdbFilters {
  search: string
  dal: Dal | null
  // Parameters-only
  category: string | null
  // Algorithms-only
  kind: AlgorithmKind | null
  availability: AlgorithmAvailability | null
  // Components-only (R3.15.7) — separate from algorithms `kind`
  // because they share no enum values and we want each tab's filter
  // to be independent.
  componentKind: ComponentKind | null
}

const EMPTY_FILTERS: MdbFilters = {
  search: '',
  dal: null,
  category: null,
  kind: null,
  availability: null,
  componentKind: null,
}

export const useMdbStore = defineStore('mdb', () => {
  // ---- Raw catalog --------------------------------------------------------
  const health = ref<MdbHealth | null>(null)
  const parameters = ref<ParameterMeta[]>([])
  const commands = ref<CommandMeta[]>([])
  const algorithms = ref<AlgorithmMeta[]>([])
  const components = ref<ComponentMeta[]>([])
  const categories = ref<string[]>([])

  // ---- Loading / error envelopes -----------------------------------------
  const loading = ref(false)
  const error = ref<string | null>(null)
  /** Set after the first successful refresh — guards against re-fetch loops. */
  const loaded = ref(false)

  /**
   * Fetch the entire catalog. Idempotent — subsequent calls are no-ops
   * unless `force` is true (used by the manual refresh button).
   */
  async function refresh(force = false): Promise<void> {
    if (loading.value) return
    if (loaded.value && !force) return
    loading.value = true
    error.value = null
    try {
      const [h, p, c, a, cmps, cats] = await Promise.all([
        getHealth(),
        listParameters(),
        listCommands(),
        listAlgorithms(),
        listComponents(),
        listCategories(),
      ])
      health.value = h
      parameters.value = p
      commands.value = c
      algorithms.value = a
      components.value = cmps
      categories.value = cats
      loaded.value = true
    } catch (err) {
      error.value = (err as Error).message ?? String(err)
      loaded.value = false
    } finally {
      loading.value = false
    }
  }

  // ---- View state ---------------------------------------------------------
  const tab = ref<MdbTab>('parameters')
  const filters = ref<MdbFilters>({ ...EMPTY_FILTERS })
  const selectedKey = ref<string | null>(null)

  function setTab(next: MdbTab): void {
    tab.value = next
    selectedKey.value = null
    // Filter dimensions are tab-specific — clear cross-tab leftovers
    // so toggling tabs doesn't silently hide rows.
    filters.value = { ...EMPTY_FILTERS, search: filters.value.search }
  }

  function resetFilters(): void {
    filters.value = { ...EMPTY_FILTERS }
  }

  function selectKey(key: string | null): void {
    selectedKey.value = key
  }

  // ---- Filtered views -----------------------------------------------------
  const searchTerm = computed(() => filters.value.search.trim().toLowerCase())

  function _matchSearch(needle: string, ...haystacks: string[]): boolean {
    if (!needle) return true
    for (const h of haystacks) {
      if (h.toLowerCase().includes(needle)) return true
    }
    return false
  }

  const filteredParameters = computed<ParameterMeta[]>(() => {
    const f = filters.value
    const needle = searchTerm.value
    return parameters.value.filter((p) => {
      if (f.dal && p.dal !== f.dal) return false
      if (f.category && p.category !== f.category) return false
      if (!_matchSearch(needle, p.name, p.description_en, p.unit, p.category)) {
        return false
      }
      return true
    })
  })

  const filteredCommands = computed<CommandMeta[]>(() => {
    const f = filters.value
    const needle = searchTerm.value
    return commands.value.filter((c) => {
      if (f.dal && c.dal !== f.dal) return false
      if (!_matchSearch(needle, c.name, c.description_en)) return false
      return true
    })
  })

  const filteredAlgorithms = computed<AlgorithmMeta[]>(() => {
    const f = filters.value
    const needle = searchTerm.value
    return algorithms.value.filter((a) => {
      if (f.dal && a.dal !== f.dal) return false
      if (f.kind && a.kind !== f.kind) return false
      if (f.availability && a.availability !== f.availability) return false
      if (!_matchSearch(needle, a.id, a.label, a.description_en, a.kind)) {
        return false
      }
      return true
    })
  })

  const filteredComponents = computed<ComponentMeta[]>(() => {
    const f = filters.value
    const needle = searchTerm.value
    return components.value.filter((c) => {
      if (f.dal && c.dal !== f.dal) return false
      if (f.componentKind && c.kind !== f.componentKind) return false
      if (!_matchSearch(needle, c.id, c.label, c.description_en, c.kind)) {
        return false
      }
      return true
    })
  })

  // ---- Selection lookups --------------------------------------------------
  const selectedParameter = computed<ParameterMeta | null>(() => {
    if (tab.value !== 'parameters' || !selectedKey.value) return null
    return parameters.value.find((p) => p.name === selectedKey.value) ?? null
  })

  const selectedCommand = computed<CommandMeta | null>(() => {
    if (tab.value !== 'commands' || !selectedKey.value) return null
    return commands.value.find((c) => c.name === selectedKey.value) ?? null
  })

  const selectedAlgorithm = computed<AlgorithmMeta | null>(() => {
    if (tab.value !== 'algorithms' || !selectedKey.value) return null
    return algorithms.value.find((a) => a.id === selectedKey.value) ?? null
  })

  const selectedComponent = computed<ComponentMeta | null>(() => {
    if (tab.value !== 'components' || !selectedKey.value) return null
    return components.value.find((c) => c.id === selectedKey.value) ?? null
  })

  return {
    // Catalog
    health,
    parameters,
    commands,
    algorithms,
    components,
    categories,
    // Loading
    loading,
    error,
    loaded,
    refresh,
    // View
    tab,
    filters,
    selectedKey,
    setTab,
    resetFilters,
    selectKey,
    // Filtered
    filteredParameters,
    filteredCommands,
    filteredAlgorithms,
    filteredComponents,
    // Selection
    selectedParameter,
    selectedCommand,
    selectedAlgorithm,
    selectedComponent,
  }
})
