/**
 * Vitest unit tests for the MDB Pinia store (J-R3.15.9).
 *
 * Covers:
 *   • Single-shot `refresh()` populates every catalog slot.
 *   • Idempotent — a second call with no `force` is a no-op.
 *   • Filtering by DAL / category / kind / availability narrows the
 *     computed lists predictably.
 *   • Search hits name + description case-insensitively.
 *   • `setTab()` clears tab-specific filters but preserves search.
 *   • Selection lookups return the right entity per active tab.
 *   • Errors are captured on the store and don't throw to callers.
 */
import { setActivePinia, createPinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import * as mdbApi from '@/api/mdb'
import type {
  AlgorithmMeta,
  CommandMeta,
  ComponentMeta,
  MdbHealth,
  ParameterMeta,
} from '@/api/mdb'
import { useMdbStore } from '../useMdbStore'

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

const HEALTH: MdbHealth = {
  schema_sha256: 'a'.repeat(64),
  schema_version: [3, 15, 9] as const,
  parameter_count: 2,
  command_count: 1,
  algorithm_count: 2,
  component_count: 2,
}

const PARAMS: ParameterMeta[] = [
  {
    name: 'mass_kg',
    type: 'double',
    unit: 'kg',
    range: [0, 1000],
    dal: 'B',
    category: 'vehicle',
    rate_hz: 0,
    srs_refs: ['SR-VEH-001'],
    description_en: 'Vehicle mass',
    description_ar: '',
  },
  {
    name: 'thrust_N',
    type: 'double',
    unit: 'N',
    range: [0, 1.0e6],
    dal: 'A',
    category: 'propulsion',
    rate_hz: 100,
    srs_refs: ['SR-PRO-001'],
    description_en: 'Engine thrust',
    description_ar: '',
  },
]

const COMMANDS: CommandMeta[] = [
  {
    name: 'set_mode',
    args: [],
    verification_required: true,
    dal: 'A',
    srs_refs: [],
    description_en: 'Mode setter',
    description_ar: '',
  },
]

const ALGOS: AlgorithmMeta[] = [
  {
    id: 'pn',
    kind: 'guidance',
    label: 'Proportional Navigation',
    availability: 'available',
    dal: 'B',
    phases: ['midcourse'],
    srs_refs: [],
    description_en: 'Classical PN',
    description_ar: '',
  },
  {
    id: 'pid-cascade',
    kind: 'control',
    label: 'PID Cascade',
    availability: 'available',
    dal: 'A',
    phases: [],
    srs_refs: [],
    description_en: 'Three-axis cascade',
    description_ar: '',
  },
]

const COMPONENTS: ComponentMeta[] = [
  {
    id: 'imu_primary',
    kind: 'imu',
    label: 'Primary IMU',
    dal: 'A',
    srs_refs: ['SR-MDB-008'],
    description_en: 'Primary 6-DOF IMU',
    description_ar: '',
  },
  {
    id: 'pyro',
    kind: 'pyro',
    label: 'Pyrotechnic firing block',
    dal: 'A',
    srs_refs: ['SR-MDB-008'],
    description_en: 'Multi-channel pyro driver',
    description_ar: '',
  },
]

const CATEGORIES = ['propulsion', 'vehicle']

function _stubApi() {
  vi.spyOn(mdbApi, 'getHealth').mockResolvedValue(HEALTH)
  vi.spyOn(mdbApi, 'listParameters').mockResolvedValue(PARAMS)
  vi.spyOn(mdbApi, 'listCommands').mockResolvedValue(COMMANDS)
  vi.spyOn(mdbApi, 'listAlgorithms').mockResolvedValue(ALGOS)
  vi.spyOn(mdbApi, 'listComponents').mockResolvedValue(COMPONENTS)
  vi.spyOn(mdbApi, 'listCategories').mockResolvedValue(CATEGORIES)
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.restoreAllMocks()
})

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

describe('useMdbStore — refresh()', () => {
  it('populates every catalog slot on first refresh', async () => {
    _stubApi()
    const store = useMdbStore()
    await store.refresh()
    expect(store.health).toEqual(HEALTH)
    expect(store.parameters).toHaveLength(2)
    expect(store.commands).toHaveLength(1)
    expect(store.algorithms).toHaveLength(2)
    expect(store.categories).toEqual(['propulsion', 'vehicle'])
    expect(store.loaded).toBe(true)
    expect(store.error).toBeNull()
  })

  it('is idempotent — second call without force is a no-op', async () => {
    _stubApi()
    const store = useMdbStore()
    await store.refresh()
    await store.refresh()
    // Each endpoint stub should be called exactly once.
    expect(mdbApi.getHealth).toHaveBeenCalledTimes(1)
    expect(mdbApi.listParameters).toHaveBeenCalledTimes(1)
  })

  it('re-fetches when force=true', async () => {
    _stubApi()
    const store = useMdbStore()
    await store.refresh()
    await store.refresh(true)
    expect(mdbApi.getHealth).toHaveBeenCalledTimes(2)
  })

  it('captures errors on the store without throwing', async () => {
    vi.spyOn(mdbApi, 'getHealth').mockRejectedValue(new Error('boom'))
    vi.spyOn(mdbApi, 'listParameters').mockResolvedValue([])
    vi.spyOn(mdbApi, 'listCommands').mockResolvedValue([])
    vi.spyOn(mdbApi, 'listAlgorithms').mockResolvedValue([])
    vi.spyOn(mdbApi, 'listComponents').mockResolvedValue([])
    vi.spyOn(mdbApi, 'listCategories').mockResolvedValue([])
    const store = useMdbStore()
    await expect(store.refresh()).resolves.toBeUndefined()
    expect(store.error).toBe('boom')
    expect(store.loaded).toBe(false)
  })

  it('populates components alongside other catalogs', async () => {
    _stubApi()
    const store = useMdbStore()
    await store.refresh()
    expect(store.components).toHaveLength(2)
    expect(store.components.map((c) => c.id)).toEqual(['imu_primary', 'pyro'])
  })
})

describe('useMdbStore — filters', () => {
  it('filters parameters by DAL', async () => {
    _stubApi()
    const store = useMdbStore()
    await store.refresh()
    store.filters.dal = 'A'
    expect(store.filteredParameters.map((p) => p.name)).toEqual(['thrust_N'])
  })

  it('filters parameters by category', async () => {
    _stubApi()
    const store = useMdbStore()
    await store.refresh()
    store.filters.category = 'vehicle'
    expect(store.filteredParameters.map((p) => p.name)).toEqual(['mass_kg'])
  })

  it('search hits parameter name + description (case-insensitive)', async () => {
    _stubApi()
    const store = useMdbStore()
    await store.refresh()
    store.filters.search = 'engine'
    expect(store.filteredParameters.map((p) => p.name)).toEqual(['thrust_N'])
    store.filters.search = 'MASS'
    expect(store.filteredParameters.map((p) => p.name)).toEqual(['mass_kg'])
  })

  it('filters algorithms by kind', async () => {
    _stubApi()
    const store = useMdbStore()
    await store.refresh()
    store.setTab('algorithms')
    store.filters.kind = 'guidance'
    expect(store.filteredAlgorithms.map((a) => a.id)).toEqual(['pn'])
  })

  it('filters algorithms by availability + DAL', async () => {
    _stubApi()
    const store = useMdbStore()
    await store.refresh()
    store.setTab('algorithms')
    store.filters.availability = 'available'
    store.filters.dal = 'A'
    expect(store.filteredAlgorithms.map((a) => a.id)).toEqual(['pid-cascade'])
  })

  it('filters commands by DAL', async () => {
    _stubApi()
    const store = useMdbStore()
    await store.refresh()
    store.setTab('commands')
    store.filters.dal = 'A'
    expect(store.filteredCommands.map((c) => c.name)).toEqual(['set_mode'])
    store.filters.dal = 'B'
    expect(store.filteredCommands).toHaveLength(0)
  })

  it('filters components by componentKind', async () => {
    _stubApi()
    const store = useMdbStore()
    await store.refresh()
    store.setTab('components')
    store.filters.componentKind = 'imu'
    expect(store.filteredComponents.map((c) => c.id)).toEqual(['imu_primary'])
    store.filters.componentKind = 'pyro'
    expect(store.filteredComponents.map((c) => c.id)).toEqual(['pyro'])
  })

  it('filters components by DAL + componentKind together', async () => {
    _stubApi()
    const store = useMdbStore()
    await store.refresh()
    store.setTab('components')
    store.filters.dal = 'A'
    store.filters.componentKind = 'imu'
    expect(store.filteredComponents.map((c) => c.id)).toEqual(['imu_primary'])
  })

  it('search hits component label + description', async () => {
    _stubApi()
    const store = useMdbStore()
    await store.refresh()
    store.setTab('components')
    store.filters.search = 'pyro'
    expect(store.filteredComponents.map((c) => c.id)).toEqual(['pyro'])
  })
})

describe('useMdbStore — setTab()', () => {
  it('clears tab-specific filters but preserves search', async () => {
    _stubApi()
    const store = useMdbStore()
    await store.refresh()
    store.filters.search = 'pn'
    store.filters.dal = 'A'
    store.filters.category = 'vehicle'
    store.setTab('algorithms')
    expect(store.filters.search).toBe('pn') // preserved
    expect(store.filters.dal).toBeNull()
    expect(store.filters.category).toBeNull()
  })

  it('clears the active selection when changing tabs', async () => {
    _stubApi()
    const store = useMdbStore()
    await store.refresh()
    store.selectKey('mass_kg')
    expect(store.selectedKey).toBe('mass_kg')
    store.setTab('algorithms')
    expect(store.selectedKey).toBeNull()
  })
})

describe('useMdbStore — selection', () => {
  it('returns the parameter when tab=parameters and key matches', async () => {
    _stubApi()
    const store = useMdbStore()
    await store.refresh()
    store.selectKey('mass_kg')
    expect(store.selectedParameter?.name).toBe('mass_kg')
    expect(store.selectedCommand).toBeNull()
    expect(store.selectedAlgorithm).toBeNull()
  })

  it('returns the algorithm when tab=algorithms and id matches', async () => {
    _stubApi()
    const store = useMdbStore()
    await store.refresh()
    store.setTab('algorithms')
    store.selectKey('pn')
    expect(store.selectedAlgorithm?.id).toBe('pn')
    expect(store.selectedParameter).toBeNull()
  })

  it('returns the command when tab=commands and name matches', async () => {
    _stubApi()
    const store = useMdbStore()
    await store.refresh()
    store.setTab('commands')
    store.selectKey('set_mode')
    expect(store.selectedCommand?.name).toBe('set_mode')
  })

  it('returns the component when tab=components and id matches', async () => {
    _stubApi()
    const store = useMdbStore()
    await store.refresh()
    store.setTab('components')
    store.selectKey('imu_primary')
    expect(store.selectedComponent?.id).toBe('imu_primary')
    expect(store.selectedAlgorithm).toBeNull()
    expect(store.selectedParameter).toBeNull()
  })

  it('returns null when the key does not match any entity', async () => {
    _stubApi()
    const store = useMdbStore()
    await store.refresh()
    store.selectKey('does_not_exist')
    expect(store.selectedParameter).toBeNull()
  })
})

describe('useMdbStore — resetFilters()', () => {
  it('clears every filter dimension', async () => {
    _stubApi()
    const store = useMdbStore()
    await store.refresh()
    store.filters.search = 'x'
    store.filters.dal = 'A'
    store.filters.category = 'vehicle'
    store.filters.kind = 'guidance'
    store.filters.availability = 'available'
    store.filters.componentKind = 'imu'
    store.resetFilters()
    expect(store.filters).toEqual({
      search: '',
      dal: null,
      category: null,
      kind: null,
      availability: null,
      componentKind: null,
    })
  })
})
