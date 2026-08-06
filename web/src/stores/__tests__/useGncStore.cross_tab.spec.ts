// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.RULE77.2 — Rule #77 (Cross-Tab Coherence) wireup tests for the
// GNC store. The GNC store is the LEAF of the vehicle → mission → gnc
// dependency chain, so unlike the upstream stores it had NO publisher
// wired: a sign / reset / template swap in tab B never reached tab A's
// `signedAt` / `serverState` / `draft`. These tests prove BOTH halves
// of the round-trip now exist:
//
//   PUBLISHER
//     * signDraftServer          publishes gnc:signed (carries signedAt)
//     * applyTemplate            publishes gnc:draft-replaced
//     * reset (of a signed draft) publishes gnc:unsigned + draft-replaced
//
//   SUBSCRIBER (store-side rehydration — the OTHER tab)
//     * remote gnc:signed        flips local signedAt + serverState
//     * remote gnc:unsigned      clears local signedAt / signedHash
//     * remote gnc:draft-replaced re-fetches via getGncDraft
//     * self-echo is ignored     (own sourceTabId never re-enters)
//     * non-gnc events ignored   (vehicle / mission handled elsewhere)
//
// @req SR-DSN-CROSS-TAB-COHERENCE-001 Rule #23 Rule #77
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import { api } from '../../api/client'
import { useGncStore } from '../useGncStore'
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

/**
 * Capture EVERY cross-tab publish (not just the last localStorage
 * write) so a mutation that fires two events — reset() emits both an
 * `unsigned` and a `draft-replaced` — can be asserted independently.
 */
function captureAllPublishes(): WizardStateMessage[] {
  const captured: WizardStateMessage[] = []
  const orig = Object.getOwnPropertyDescriptor(localStorage, 'setItem')
  vi.spyOn(localStorage, 'setItem').mockImplementation(
    (k: string, v: string) => {
      if (k === CROSS_TAB_FALLBACK_KEY) {
        captured.push(JSON.parse(v) as WizardStateMessage)
      }
      ;(orig?.value as ((k: string, v: string) => void) | undefined)?.call(
        localStorage,
        k,
        v,
      )
    },
  )
  return captured
}

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  installLocalStorageShim()
  localStorage.removeItem('jihad.gnc.draft.v3')
  localStorage.removeItem('jihad.gnc.serverId.v1')
  _resetCrossTabForTests()
})

afterEach(() => {
  _resetCrossTabForTests()
})

describe('useGncStore — cross-tab PUBLISHER (Rule #77)', () => {
  it('publishes gnc:draft-replaced when applyTemplate swaps the whole draft', () => {
    const store = useGncStore()
    localStorage.removeItem(CROSS_TAB_FALLBACK_KEY)

    // A vetted template overwrites the entire stack — a sibling tab must
    // re-hydrate rather than keep the stale draft.
    store.applyTemplate({ createdAt: null } as never)

    const msg = latestPublishedMessage()
    expect(msg).not.toBeNull()
    expect(msg!.store).toBe('gnc')
    expect(msg!.kind).toBe('draft-replaced')
  })

  it('publishes gnc:unsigned + gnc:draft-replaced on reset() of a signed draft', () => {
    const store = useGncStore()
    // Pretend the local Pinia state was already signed (a remote tab
    // sealed it, or this tab signed then hit reset).
    ;(store as unknown as { signedAt: string | null }).signedAt =
      '2026-06-04T12:00:00Z'
    ;(store as unknown as { signedHash: string | null }).signedHash = 'old-hash'
    ;(store as unknown as { serverId: string | null }).serverId = 'gnc-reset'
    ;(store as unknown as { serverVersion: number | null }).serverVersion = 4

    const captured = captureAllPublishes()
    store.reset()

    const kinds = captured.map((m) => m.kind)
    expect(kinds, 'reset of a signed draft must emit unsigned').toContain(
      'unsigned',
    )
    expect(kinds, 'reset must also emit draft-replaced').toContain(
      'draft-replaced',
    )
    // Every message names the gnc store.
    for (const m of captured) expect(m.store).toBe('gnc')
  })

  it('does NOT publish unsigned on reset() of an UNSIGNED draft (honesty guard)', () => {
    const store = useGncStore()
    const captured = captureAllPublishes()

    store.reset()

    const kinds = captured.map((m) => m.kind)
    // Fresh draft was never signed → no `unsigned` event, only the
    // draft-replaced that any reset emits.
    expect(kinds).not.toContain('unsigned')
    expect(kinds).toContain('draft-replaced')
  })

  it('publishes gnc:signed carrying the server signedAt after signDraftServer', async () => {
    const store = useGncStore()
    // Give the store a server-backed record so the sign path proceeds.
    ;(store as unknown as { serverId: string | null }).serverId = 'gnc-1'
    ;(store as unknown as { serverVersion: number | null }).serverVersion = 1

    vi.spyOn(api, 'post').mockResolvedValueOnce({
      data: {
        id: 'gnc-1',
        ownerActor: 'op',
        draft: {},
        version: 2,
        signedAt: '2026-06-04T14:00:00Z',
        signedBy: 'op',
        signedHash: 'gnc-hash-abc',
        createdAt: null,
        lastEditedAt: null,
      },
    } as never)

    localStorage.removeItem(CROSS_TAB_FALLBACK_KEY)
    const res = await store.signDraftServer('seal gnc')
    expect(res.ok).toBe(true)

    const msg = latestPublishedMessage()
    expect(msg).not.toBeNull()
    expect(msg!.store).toBe('gnc')
    expect(msg!.kind).toBe('signed')
    expect(msg!.recordId).toBe('gnc-1')
    expect(msg!.recordVersion).toBe(2)
    expect(msg!.signedAt).toBe('2026-06-04T14:00:00Z')
    expect(msg!.signedHash).toBe('gnc-hash-abc')
  })
})

describe('useGncStore — cross-tab SUBSCRIBER (Rule #77)', () => {
  it('re-fetches the exact record before accepting a remote gnc:signed event', async () => {
    const store = useGncStore()
    store.serverId = 'gnc-1'
    const get = vi.spyOn(api, 'get').mockResolvedValueOnce({
      data: {
        id: 'gnc-1', ownerActor: 'op', draft: {}, version: 2,
        signedAt: '2026-06-04T14:00:00Z', signedBy: 'op',
        signedHash: 'server-gnc-hash', createdAt: null, lastEditedAt: null,
      },
    } as never)

    _simulateRemoteStorageEvent({
      store: 'gnc',
      kind: 'signed',
      timestamp: '2026-06-04T14:00:00Z',
      sourceTabId: 'tab_external',
      recordId: 'gnc-1', recordVersion: 2,
      signedAt: '2026-06-04T14:00:00Z', signedHash: 'wire-not-authority',
    })
    await new Promise((r) => setTimeout(r, 0))

    expect(get).toHaveBeenCalledWith('/gnc-config/drafts/gnc-1')
    expect(store.signedAt).toBe('2026-06-04T14:00:00Z')
    expect(store.signedHash).toBe('server-gnc-hash')
    expect(store.serverState).toBe('signed')
  })

  it('re-fetches before accepting a remote gnc:unsigned event', async () => {
    const store = useGncStore()
    store.serverId = 'gnc-1'
    ;(store as unknown as { signedAt: string | null }).signedAt =
      '2026-06-04T14:00:00Z'
    ;(store as unknown as { signedHash: string | null }).signedHash = 'h'
    ;(
      store as unknown as {
        serverState: 'idle' | 'syncing' | 'synced' | 'signed' | 'error' | 'offline'
      }
    ).serverState = 'signed'
    const get = vi.spyOn(api, 'get').mockResolvedValueOnce({
      data: {
        id: 'gnc-1', ownerActor: 'op', draft: {}, version: 3,
        signedAt: null, signedBy: null, signedHash: null,
        createdAt: null, lastEditedAt: null,
      },
    } as never)

    _simulateRemoteStorageEvent({
      store: 'gnc',
      kind: 'unsigned',
      timestamp: '2026-06-04T15:00:00Z',
      sourceTabId: 'tab_external',
      recordId: 'gnc-1', recordVersion: 3,
    })
    await new Promise((r) => setTimeout(r, 0))

    expect(get).toHaveBeenCalledWith('/gnc-config/drafts/gnc-1')
    expect(store.signedAt).toBeNull()
    expect(store.signedHash).toBeNull()
    expect(store.serverState).not.toBe('signed')
  })

  it('re-fetches via getGncDraft on a remote gnc:draft-replaced event', async () => {
    const store = useGncStore()
    ;(store as unknown as { serverId: string | null }).serverId = 'gnc-1'
    localStorage.setItem('jihad.gnc.serverId.v1', 'gnc-1')

    const get = vi.spyOn(api, 'get').mockResolvedValue({
      data: {
        id: 'gnc-1',
        ownerActor: 'op',
        draft: { createdAt: '2026-06-04T16:00:00Z' },
        version: 5,
        signedAt: '2026-06-04T16:00:00Z',
        signedBy: 'op',
        signedHash: 'gnc-hash-xyz',
        createdAt: null,
        lastEditedAt: null,
      },
    } as never)

    _simulateRemoteStorageEvent({
      store: 'gnc',
      kind: 'draft-replaced',
      timestamp: '2026-06-04T16:00:00Z',
      sourceTabId: 'tab_external',
    })
    // The rehydrate is async — let the microtasks settle.
    await new Promise((r) => setTimeout(r, 0))

    expect(get).toHaveBeenCalledWith('/gnc-config/drafts/gnc-1')
    expect(store.serverVersion).toBe(5)
    expect(store.signedAt).toBe('2026-06-04T16:00:00Z')
  })

  it('IGNORES its own self-echo (own sourceTabId never re-enters)', () => {
    const store = useGncStore()
    expect(store.signedAt).toBeNull()

    _simulateRemoteStorageEvent({
      store: 'gnc',
      kind: 'signed',
      timestamp: '2026-06-04T14:00:00Z',
      sourceTabId: _tabIdForTests(),
      recordId: 'gnc-self', recordVersion: 2,
      signedAt: '2026-06-04T14:00:00Z', signedHash: 'self-hash',
    })

    // The self-echo was filtered by the cross-tab helper before it
    // reached the store subscriber → local signedAt stays null.
    expect(store.signedAt).toBeNull()
  })

  it('IGNORES non-gnc events (vehicle / mission handled elsewhere)', () => {
    const store = useGncStore()
    expect(store.signedAt).toBeNull()

    _simulateRemoteStorageEvent({
      store: 'vehicle',
      kind: 'signed',
      timestamp: '2026-06-04T14:00:00Z',
      sourceTabId: 'tab_external',
      recordId: 'veh-1', recordVersion: 2,
      signedAt: '2026-06-04T14:00:00Z', signedHash: 'vehicle-hash',
    })

    expect(store.signedAt).toBeNull()
  })
})
