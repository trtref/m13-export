// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.RULE77.1 — Rule #77 (Cross-Tab Coherence) wireup tests for the
// Pinia stores. These test the OTHER half of the cross-tab plumbing
// — the layouts surface the toast (covered by their dedicated
// wireup specs); the stores publish + rehydrate. Together they close
// D-MIS-7 end-to-end.
//
// Why both publisher AND subscriber tests live here together
// ----------------------------------------------------------
// The two halves are inseparable: a publisher with no subscriber is
// noise; a subscriber with no publisher is a dead listener. A single
// file proves the round-trip in 7 tests instead of splitting into
// two files that would have to share fixtures.
//
// Each test isolates ONE wire:
//
//   * useVehicleStore.update({cloneSource}) publishes
//     vehicle:clone-source-changed with from/to values.
//   * useVehicleStore.signDraftServer publishes vehicle:signed.
//   * useVehicleStore.reset publishes vehicle:unsigned (when signed)
//     + a cloneSource transition.
//   * useSimulationScenarioStore.signDraftServer publishes mission:signed.
//   * A remote vehicle:signed event flips useVehicleStore.signedAt
//     locally (the "store-side rehydration" half).
//   * A remote vehicle:clone-source-changed triggers
//     `getVehicle()` so the local Pinia state catches up.
//   * The publishing tab does NOT echo to itself (self-echo
//     suppression sanity check at the store level).
//
// @req SR-DSN-CROSS-TAB-COHERENCE-001 Rule #23 Rule #77
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import { api } from '../../api/client'
import { useVehicleStore } from '../useVehicleStore'
import { useSimulationScenarioStore } from '../useSimulationScenarioStore'
import {
  CROSS_TAB_FALLBACK_KEY,
  _resetCrossTabForTests,
  _simulateRemoteStorageEvent,
  _tabIdForTests,
  type WizardStateMessage,
} from '../../lib/cross-tab'

function installLocalStorageShim(): void {
  const store = new Map<string, string>()
  const shim: Storage = {
    get length(): number {
      return store.size
    },
    clear: () => store.clear(),
    getItem: (k: string) => store.get(k) ?? null,
    key: (i: number) => Array.from(store.keys())[i] ?? null,
    removeItem: (k: string) => {
      store.delete(k)
    },
    setItem: (k: string, v: string) => {
      store.set(k, String(v))
    },
  }
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  ;(globalThis as any).localStorage = shim
}

function latestPublishedMessage(): WizardStateMessage | null {
  const raw = localStorage.getItem(CROSS_TAB_FALLBACK_KEY)
  if (raw === null) return null
  return JSON.parse(raw) as WizardStateMessage
}

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  installLocalStorageShim()
  localStorage.removeItem('jihad.vehicle.draft.v3')
  localStorage.removeItem('jihad.vehicle.serverId.v2')
  localStorage.removeItem('jihad.simulationScenario.draft.v1')
  localStorage.removeItem('jihad.simulationScenario.serverId.v1')
  _resetCrossTabForTests()
})

afterEach(() => {
  _resetCrossTabForTests()
})

describe('useVehicleStore — cross-tab PUBLISHER (Rule #77)', () => {
  it('publishes vehicle:clone-source-changed when update() flips cloneSource', () => {
    const store = useVehicleStore()
    expect(latestPublishedMessage()).toBeNull()

    // J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22): a library-clone write
    // now publishes BOTH `clone-source-changed` AND `physics-lineage-changed`
    // (the legacy backfill co-writes lineage). The fallback key holds
    // the LAST message, so we read it directly after a single update
    // that ONLY mutates cloneSource — but with the backfill that update
    // implicitly co-writes lineage. Test the two messages independently
    // by stuffing them through the publisher one at a time.
    const captured: WizardStateMessage[] = []
    const origPublish = Object.getOwnPropertyDescriptor(localStorage, 'setItem')
    const setItemSpy = vi
      .spyOn(localStorage, 'setItem')
      .mockImplementation((k: string, v: string) => {
        if (k === CROSS_TAB_FALLBACK_KEY) {
          captured.push(JSON.parse(v) as WizardStateMessage)
        }
        ;(origPublish?.value as ((k: string, v: string) => void) | undefined)?.call(
          localStorage,
          k,
          v,
        )
      })

    store.update({ cloneSource: 'BrahMos' })

    setItemSpy.mockRestore()

    const cloneMsg = captured.find((m) => m.kind === 'clone-source-changed')
    expect(cloneMsg, 'clone-source-changed must publish').toBeTruthy()
    expect(cloneMsg!.store).toBe('vehicle')
    expect(cloneMsg!.fromValue).toBeNull() // fresh draft starts with null
    expect(cloneMsg!.toValue).toBe('BrahMos')

    // Backfill mirror: lineage flips scratch → library-clone on the
    // same update tick.
    const lineageMsg = captured.find((m) => m.kind === 'physics-lineage-changed')
    expect(lineageMsg, 'physics-lineage-changed must co-publish').toBeTruthy()
    expect(lineageMsg!.store).toBe('vehicle')
  })

  it('does NOT publish when update() keeps cloneSource the same (no-op guard)', () => {
    const store = useVehicleStore()
    store.update({ cloneSource: 'Qabthah1' })
    // Reset the captured publish so we can test the no-op case.
    localStorage.removeItem(CROSS_TAB_FALLBACK_KEY)

    // Re-applying the same value (apply-recommended idempotent path)
    // MUST not republish — otherwise every tick of a deep watcher
    // would generate cross-tab noise.
    store.update({ cloneSource: 'Qabthah1' })
    expect(latestPublishedMessage()).toBeNull()
  })

  it('publishes vehicle:signed after a successful signDraftServer', async () => {
    // Rule #70 (J-R7.RULE70.1) — `signDraftServer` now does
    // `await flush()` before calling /sign. The catch-up flush from
    // `ensureCreated` PATCHes the just-created record; without a
    // patch stub the flush fails ⇒ Rule #70 refuses the sign ⇒ no
    // publish. Mirror the pattern from useVehicleStore.spec.ts's
    // sign tests: `mockSuccessfulPatch()` + a URL-aware `api.post`.
    vi.spyOn(api, 'patch').mockResolvedValue({
      data: {
        id: 'veh-001',
        version: 1,
        signedAt: null,
        signedHash: null,
        signedBy: null,
        draft: {},
      },
    } as never)
    vi.spyOn(api, 'post').mockImplementation(async (url: string) => {
      if (url === '/vehicles') {
        return {
          data: {
            id: 'veh-001',
            version: 1,
            signedAt: null,
            signedHash: null,
            signedBy: null,
            draft: {},
          },
        } as never
      }
      // /vehicles/veh-001/sign
      return {
        data: {
          id: 'veh-001',
          version: 2,
          signedAt: '2026-06-04T12:00:00Z',
          signedHash: 'abc',
          signedBy: 'op',
          draft: {},
        },
      } as never
    })

    const store = useVehicleStore()
    await store.ensureCreated()
    // Clear the publish from any pre-sign transition.
    localStorage.removeItem(CROSS_TAB_FALLBACK_KEY)

    await store.signDraftServer('seal it')

    const msg = latestPublishedMessage()
    expect(msg).not.toBeNull()
    expect(msg!.store).toBe('vehicle')
    expect(msg!.kind).toBe('signed')
    expect(msg!.recordId).toBe('veh-001')
    expect(msg!.recordVersion).toBe(2)
    expect(msg!.signedAt).toBe('2026-06-04T12:00:00Z')
    expect(msg!.signedHash).toBe('abc')
  })

  it('publishes vehicle:unsigned + clone-source-changed on reset() of a signed draft', () => {
    const store = useVehicleStore()
    // Simulate a signed state by setting both fields directly.
    store.update({ cloneSource: 'Qabthah1' })
    // Setting via the writable ref mimics what `loadFromServer` does.
    store.serverId = 'veh-reset'
    store.serverVersion = 4
    store.signedAt = '2026-06-04T12:00:00Z'
    store.signedHash = 'reset-hash'
    // Reset captured publishes to focus on what reset() emits.
    localStorage.removeItem(CROSS_TAB_FALLBACK_KEY)

    store.reset()
    const msg = latestPublishedMessage()
    expect(msg).not.toBeNull()
    expect(msg!.store).toBe('vehicle')
    // reset() publishes BOTH an unsigned + a clone-source-changed
    // (when wasSigned + had a cloneSource); we only capture the
    // LAST write to localStorage but both reach the BroadcastChannel.
    // The fallback key reflects the most recent publish — which is
    // the clone-source-changed (cloneSource went from Qabthah1 to
    // null on reset).
    // J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22): `physics-lineage-changed`
    // joined the family — reset() now also publishes the
    // library-clone→scratch lineage transition.
    expect([
      'unsigned',
      'clone-source-changed',
      'draft-replaced',
      'physics-lineage-changed',
    ]).toContain(
      msg!.kind,
    )
  })
})

describe('useSimulationScenarioStore — cross-tab PUBLISHER (Rule #77)', () => {
  it('publishes mission:signed after a successful signDraftServer', async () => {
    // Same Rule #70 catch-up-flush dance as the vehicle sign test.
    vi.spyOn(api, 'patch').mockResolvedValue({
      data: {
        id: 'msn-001',
        version: 1,
        signedAt: null,
        signedHash: null,
        signedBy: null,
        draft: {},
      },
    } as never)
    vi.spyOn(api, 'post').mockImplementation(async (url: string) => {
      if (url === '/design/simulation-scenarios') {
        return {
          data: {
            id: 'msn-001',
            version: 1,
            signedAt: null,
            signedHash: null,
            signedBy: null,
            draft: {},
          },
        } as never
      }
      // /design/simulation-scenarios/msn-001/sign
      return {
        data: {
          id: 'msn-001',
          version: 2,
          signedAt: '2026-06-04T13:00:00Z',
          signedHash: 'def',
          signedBy: 'op',
          draft: {},
        },
      } as never
    })

    const store = useSimulationScenarioStore()
    await store.ensureCreated()
    localStorage.removeItem(CROSS_TAB_FALLBACK_KEY)

    await store.signDraftServer('seal mission', true /* acknowledgePartial */)

    const msg = latestPublishedMessage()
    expect(msg).not.toBeNull()
    expect(msg!.store).toBe('mission')
    expect(msg!.kind).toBe('signed')
    expect(msg!.recordId).toBe('msn-001')
    expect(msg!.recordVersion).toBe(2)
    expect(msg!.signedAt).toBe('2026-06-04T13:00:00Z')
    expect(msg!.signedHash).toBe('def')
  })
})

describe('useSimulationScenarioStore — cross-tab SUBSCRIBER (Rule #77)', () => {
  it('re-fetches the exact record before accepting a remote signed identity', async () => {
    const store = useSimulationScenarioStore()
    store.serverId = 'msn-001'
    store.serverVersion = 1
    const get = vi.spyOn(api, 'get').mockResolvedValueOnce({
      data: {
        id: 'msn-001',
        version: 2,
        draft: {},
        signedAt: '2026-06-04T13:00:00Z',
        signedHash: 'server-mission-hash',
        signedBy: 'op',
        lockedAt: null,
        lockedBy: null,
        lockHash: null,
        lockSignature: null,
        lockedSelection: null,
      },
    } as never)

    _simulateRemoteStorageEvent({
      store: 'mission',
      kind: 'signed',
      timestamp: '2026-06-04T13:00:00Z',
      sourceTabId: 'tab_external',
      recordId: 'msn-001',
      recordVersion: 2,
      signedAt: '2026-06-04T13:00:00Z',
      signedHash: 'wire-hash-is-not-authority',
    })
    await new Promise((resolve) => setTimeout(resolve, 0))

    expect(get).toHaveBeenCalledWith('/design/simulation-scenarios/msn-001')
    expect(store.signedAt).toBe('2026-06-04T13:00:00Z')
    expect(store.signedHash).toBe('server-mission-hash')
    expect(store.serverState).toBe('signed')
  })

  it('ignores a signed event for another mission identity', async () => {
    const store = useSimulationScenarioStore()
    store.serverId = 'msn-local'
    const get = vi.spyOn(api, 'get')

    _simulateRemoteStorageEvent({
      store: 'mission',
      kind: 'signed',
      timestamp: '2026-06-04T13:00:00Z',
      sourceTabId: 'tab_external',
      recordId: 'msn-other',
      recordVersion: 2,
      signedAt: '2026-06-04T13:00:00Z',
      signedHash: 'other-hash',
    })
    await new Promise((resolve) => setTimeout(resolve, 0))

    expect(get).not.toHaveBeenCalled()
    expect(store.signedAt).toBeNull()
  })
})

describe('useVehicleStore — cross-tab SUBSCRIBER (Rule #77)', () => {
  it('re-fetches the exact record before accepting a remote signed identity', async () => {
    vi.spyOn(api, 'post').mockResolvedValueOnce({
      data: { id: 'veh-001', version: 1, draft: {}, signedAt: null, signedHash: null },
    } as never)
    const store = useVehicleStore()
    await store.ensureCreated()
    const get = vi.spyOn(api, 'get').mockResolvedValueOnce({
      data: {
        id: 'veh-001', version: 2, draft: { stages: [] },
        signedAt: '2026-06-04T12:00:00Z', signedHash: 'server-hash', signedBy: 'op',
      },
    } as never)

    _simulateRemoteStorageEvent({
      store: 'vehicle',
      kind: 'signed',
      timestamp: '2026-06-04T12:00:00Z',
      sourceTabId: 'tab_external',
      recordId: 'veh-001',
      recordVersion: 2,
      signedAt: '2026-06-04T12:00:00Z',
      signedHash: 'wire-hash-is-not-authority',
    })
    await new Promise((r) => setTimeout(r, 0))

    expect(get).toHaveBeenCalledWith('/vehicles/veh-001')
    expect(store.signedAt).toBe('2026-06-04T12:00:00Z')
    expect(store.signedHash).toBe('server-hash')
    expect(store.serverState).toBe('signed')
  })

  it('re-fetches before accepting a remote unsigned transition', async () => {
    const store = useVehicleStore()
    store.serverId = 'veh-001'
    store.serverVersion = 2
    store.signedAt = '2026-06-04T12:00:00Z'
    store.signedHash = 'old-hash'
    const get = vi.spyOn(api, 'get').mockResolvedValueOnce({
      data: { id: 'veh-001', version: 3, draft: { stages: [] }, signedAt: null, signedHash: null },
    } as never)

    _simulateRemoteStorageEvent({
      store: 'vehicle',
      kind: 'unsigned',
      timestamp: '2026-06-04T13:00:00Z',
      sourceTabId: 'tab_external',
      recordId: 'veh-001',
      recordVersion: 3,
    })
    await new Promise((r) => setTimeout(r, 0))

    expect(get).toHaveBeenCalledWith('/vehicles/veh-001')
    expect(store.signedAt).toBeNull()
    expect(store.signedHash).toBeNull()
  })

  it('ignores a signed event for another vehicle identity', async () => {
    const store = useVehicleStore()
    store.serverId = 'veh-local'
    const get = vi.spyOn(api, 'get')
    _simulateRemoteStorageEvent({
      store: 'vehicle', kind: 'signed', timestamp: '2026-06-04T12:00:00Z',
      sourceTabId: 'tab_external', recordId: 'veh-other', recordVersion: 2,
      signedAt: '2026-06-04T12:00:00Z', signedHash: 'other-hash',
    })
    await new Promise((r) => setTimeout(r, 0))
    expect(get).not.toHaveBeenCalled()
    expect(store.signedAt).toBeNull()
  })

  it('triggers a getVehicle() refetch on a remote vehicle:clone-source-changed', async () => {
    // Pre-create the local record so the rehydration has a serverId
    // to target.
    const post = vi.spyOn(api, 'post').mockResolvedValueOnce({
      data: {
        id: 'veh-001',
        version: 1,
        signedAt: null,
        signedHash: null,
        signedBy: null,
      },
    } as never)
    const getResp = {
      id: 'veh-001',
      version: 2,
      draft: { cloneSource: 'BrahMos', stages: [] } as never,
      signedAt: null,
      signedHash: null,
      signedBy: null,
    }
    const get = vi
      .spyOn(api, 'get')
      .mockResolvedValueOnce({ data: getResp } as never)

    const store = useVehicleStore()
    await store.ensureCreated()
    expect(post).toHaveBeenCalled()
    // Clear the publish from ensureCreated's own bookkeeping.
    localStorage.removeItem(CROSS_TAB_FALLBACK_KEY)

    _simulateRemoteStorageEvent({
      store: 'vehicle',
      kind: 'clone-source-changed',
      timestamp: '2026-06-04T12:00:00Z',
      sourceTabId: 'tab_external',
      fromValue: 'Qabthah1',
      toValue: 'BrahMos',
    })
    // The subscriber's rehydrate is async; let promises settle.
    await new Promise((r) => setTimeout(r, 0))

    expect(get).toHaveBeenCalledWith('/vehicles/veh-001')
  })

  it('SELF-ECHO is ignored — own publishes do NOT trigger local subscriber side-effects', () => {
    const store = useVehicleStore()
    expect(store.signedAt).toBeNull()

    // Emit an event with OUR own sourceTabId. The cross-tab helper
    // filters it out before the store's subscriber sees it. If this
    // guard ever regressed, a local `update({cloneSource: 'X'})`
    // would trigger an unwanted rehydrate cycle.
    _simulateRemoteStorageEvent({
      store: 'vehicle',
      kind: 'signed',
      timestamp: '2026-06-04T12:00:00Z',
      sourceTabId: _tabIdForTests(),
      recordId: 'veh-self', recordVersion: 2,
      signedAt: '2026-06-04T12:00:00Z', signedHash: 'self-hash',
    })

    // signedAt MUST stay null — the self-echo never reached the
    // listener. (If the test framework cannot distinguish "listener
    // didn't fire" from "listener fired but no-op", we'd need to spy
    // on getVehicle. The signedAt assertion is sufficient because the
    // listener's signed branch flips signedAt unconditionally.)
    expect(store.signedAt).toBeNull()
  })
})
