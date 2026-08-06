/**
 * Vitest unit tests for the Live Parameter Store (R3.14, J-R3.14.5).
 *
 * Covers:
 *   - `refresh()` populates rows + store_version + flightMode.
 *   - `stagePending` / `revertPending` don't round-trip to the server.
 *   - `apply` surfaces server errors and reverts pendingValue.
 *   - `_applyStreamEvent` correctly folds `param_changed`, `store_version`
 *     and `rollback` events into the local state.
 *   - Derived `byId` map stays consistent as rows change.
 */
import { setActivePinia, createPinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import * as paramsApi from '@/api/parameters'
import type {
  ParamRecord,
  ParamSummary,
  StoreInfo,
} from '@/api/parameters'
import { useParametersStore } from '../useParametersStore'

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

const INFO: StoreInfo = {
  store_version: 3,
  record_count: 2,
  flight_mode: false,
}

const ROWS: ParamSummary[] = [
  {
    id: 'pn_gain_n',
    kind: 'scalar',
    value: 4.0,
    version: 1,
    dal: 'B',
    reload: 'hot',
    range: [2.1, 10.0],
    unit: 'dimensionless',
  },
  {
    id: 'pid_outer_kp',
    kind: 'scalar',
    value: 1.5,
    version: 0,
    dal: 'B',
    reload: 'hot',
    range: [0.1, 10.0],
    unit: 'dimensionless',
  },
]

function makeRecord(overrides: Partial<ParamRecord> = {}): ParamRecord {
  return {
    id: 'pn_gain_n',
    kind: 'scalar',
    value: 4.0,
    version: 1,
    dal: 'B',
    reload: 'hot',
    timestamp_ns: 1_700_000_000_000_000_000,
    author: 'operator',
    signature_b64: 'AAAA',
    range: [1.0, 10.0],
    unit: 'dimensionless',
    ...overrides,
  }
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.restoreAllMocks()
})

// ---------------------------------------------------------------------------
// refresh()
// ---------------------------------------------------------------------------

describe('refresh()', () => {
  it('populates rows, store_version and flight_mode on first call', async () => {
    vi.spyOn(paramsApi, 'getParametersInfo').mockResolvedValue(INFO)
    vi.spyOn(paramsApi, 'listParameters').mockResolvedValue(ROWS)

    const store = useParametersStore()
    await store.refresh()

    expect(store.loaded).toBe(true)
    expect(store.storeVersion).toBe(3)
    expect(store.flightMode).toBe(false)
    expect(store.rows).toHaveLength(2)
    expect(store.rows[0].pendingValue).toBe(4.0)
    expect(store.rows[0].saving).toBe(false)
    expect(store.rows[0].error).toBeNull()
  })

  it('is idempotent without force=true', async () => {
    const infoSpy = vi.spyOn(paramsApi, 'getParametersInfo').mockResolvedValue(INFO)
    vi.spyOn(paramsApi, 'listParameters').mockResolvedValue(ROWS)

    const store = useParametersStore()
    await store.refresh()
    await store.refresh()

    expect(infoSpy).toHaveBeenCalledTimes(1)
  })

  it('re-fetches when force=true', async () => {
    const infoSpy = vi.spyOn(paramsApi, 'getParametersInfo').mockResolvedValue(INFO)
    vi.spyOn(paramsApi, 'listParameters').mockResolvedValue(ROWS)

    const store = useParametersStore()
    await store.refresh()
    await store.refresh(true)

    expect(infoSpy).toHaveBeenCalledTimes(2)
  })

  it('captures fetch errors onto initError', async () => {
    vi.spyOn(paramsApi, 'getParametersInfo').mockRejectedValue(
      new Error('boom'),
    )

    const store = useParametersStore()
    await store.refresh()

    expect(store.initError).toBe('boom')
    expect(store.loaded).toBe(false)
  })
})

// ---------------------------------------------------------------------------
// stagePending / revertPending
// ---------------------------------------------------------------------------

describe('stagePending / revertPending', () => {
  it('mutates pendingValue without hitting the server', async () => {
    vi.spyOn(paramsApi, 'getParametersInfo').mockResolvedValue(INFO)
    vi.spyOn(paramsApi, 'listParameters').mockResolvedValue(ROWS)
    const setSpy = vi.spyOn(paramsApi, 'setParameter')

    const store = useParametersStore()
    await store.refresh()

    store.stagePending('pn_gain_n', 5.5)
    expect(store.get('pn_gain_n')!.pendingValue).toBe(5.5)
    expect(store.get('pn_gain_n')!.value).toBe(4.0)
    expect(setSpy).not.toHaveBeenCalled()
  })

  it('revertPending restores value without server call', async () => {
    vi.spyOn(paramsApi, 'getParametersInfo').mockResolvedValue(INFO)
    vi.spyOn(paramsApi, 'listParameters').mockResolvedValue(ROWS)

    const store = useParametersStore()
    await store.refresh()

    store.stagePending('pn_gain_n', 5.5)
    store.revertPending('pn_gain_n')
    expect(store.get('pn_gain_n')!.pendingValue).toBe(4.0)
  })

  it('stagePending on unknown id is a no-op', async () => {
    vi.spyOn(paramsApi, 'getParametersInfo').mockResolvedValue(INFO)
    vi.spyOn(paramsApi, 'listParameters').mockResolvedValue(ROWS)

    const store = useParametersStore()
    await store.refresh()

    store.stagePending('does_not_exist', 99.0)
    expect(store.get('does_not_exist')).toBeUndefined()
  })
})

// ---------------------------------------------------------------------------
// apply()
// ---------------------------------------------------------------------------

describe('apply()', () => {
  it('updates row from the server response on success', async () => {
    vi.spyOn(paramsApi, 'getParametersInfo').mockResolvedValue(INFO)
    vi.spyOn(paramsApi, 'listParameters').mockResolvedValue(ROWS)
    vi.spyOn(paramsApi, 'setParameter').mockResolvedValue({
      record: makeRecord({ value: 5.5, version: 2 }),
      audit_id: 'audit-000001',
      store_version: 4,
    })

    const store = useParametersStore()
    await store.refresh()

    await store.apply('pn_gain_n', {
      value: 5.5,
      signatureB64: 'AAAA',
    })
    const row = store.get('pn_gain_n')!
    expect(row.value).toBe(5.5)
    expect(row.pendingValue).toBe(5.5)
    expect(row.version).toBe(2)
    expect(row.saving).toBe(false)
    expect(store.storeVersion).toBe(4)
  })

  it('reverts pendingValue and surfaces error on failure', async () => {
    vi.spyOn(paramsApi, 'getParametersInfo').mockResolvedValue(INFO)
    vi.spyOn(paramsApi, 'listParameters').mockResolvedValue(ROWS)
    vi.spyOn(paramsApi, 'setParameter').mockRejectedValue({
      response: { data: { detail: 'out of range' } },
    })

    const store = useParametersStore()
    await store.refresh()
    store.stagePending('pn_gain_n', 999)

    await expect(
      store.apply('pn_gain_n', { value: 999, signatureB64: 'A' }),
    ).rejects.toBeTruthy()

    const row = store.get('pn_gain_n')!
    expect(row.value).toBe(4.0)
    expect(row.pendingValue).toBe(4.0)  // reverted
    expect(row.saving).toBe(false)
    expect(row.error).toBe('out of range')
  })
})

// ---------------------------------------------------------------------------
// _applyStreamEvent
// ---------------------------------------------------------------------------

describe('_applyStreamEvent', () => {
  it('param_changed updates row + store_version', async () => {
    vi.spyOn(paramsApi, 'getParametersInfo').mockResolvedValue(INFO)
    vi.spyOn(paramsApi, 'listParameters').mockResolvedValue(ROWS)

    const store = useParametersStore()
    await store.refresh()

    store._applyStreamEvent({
      type: 'param_changed',
      id: 'pn_gain_n',
      version: 9,
      store_version: 11,
      timestamp_ns: 0,
      author: 'other_user',
      value: 7.7,
      reload: 'hot',
    })

    const row = store.get('pn_gain_n')!
    expect(row.value).toBe(7.7)
    expect(row.pendingValue).toBe(7.7)
    expect(row.version).toBe(9)
    expect(store.storeVersion).toBe(11)
  })

  it('store_version heartbeat advances but never decreases', async () => {
    vi.spyOn(paramsApi, 'getParametersInfo').mockResolvedValue(INFO)
    vi.spyOn(paramsApi, 'listParameters').mockResolvedValue(ROWS)

    const store = useParametersStore()
    await store.refresh()

    store._applyStreamEvent({ type: 'store_version', version: 10 })
    expect(store.storeVersion).toBe(10)

    // Older heartbeats are ignored.
    store._applyStreamEvent({ type: 'store_version', version: 5 })
    expect(store.storeVersion).toBe(10)
  })

  it('rollback event triggers a full refresh', async () => {
    const infoSpy = vi.spyOn(paramsApi, 'getParametersInfo').mockResolvedValue(INFO)
    vi.spyOn(paramsApi, 'listParameters').mockResolvedValue(ROWS)

    const store = useParametersStore()
    await store.refresh()

    store._applyStreamEvent({
      type: 'rollback',
      to_version: 1,
      store_version: 5,
      entries_replayed: 2,
      audit_id: 'audit-000002',
    })
    // Give the queued microtask a chance to settle.
    await Promise.resolve()
    await Promise.resolve()

    expect(infoSpy).toHaveBeenCalledTimes(2)
  })
})

// ---------------------------------------------------------------------------
// byId
// ---------------------------------------------------------------------------

describe('byId', () => {
  it('stays consistent with rows after apply()', async () => {
    vi.spyOn(paramsApi, 'getParametersInfo').mockResolvedValue(INFO)
    vi.spyOn(paramsApi, 'listParameters').mockResolvedValue(ROWS)
    vi.spyOn(paramsApi, 'setParameter').mockResolvedValue({
      record: makeRecord({ value: 6.0, version: 2 }),
      audit_id: 'audit-000001',
      store_version: 4,
    })

    const store = useParametersStore()
    await store.refresh()
    expect(store.byId.get('pn_gain_n')!.value).toBe(4.0)

    await store.apply('pn_gain_n', { value: 6, signatureB64: 'A' })
    expect(store.byId.get('pn_gain_n')!.value).toBe(6.0)
  })
})
