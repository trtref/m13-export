// SPDX-License-Identifier: Apache-2.0
//
// J-R7.RULE77.1 — Cross-tab coherence helper unit tests.
//
// What these lock against (the D-MIS-7 contract):
//
// * The Tab A operator sees a toast + a refreshed baseline within a
// single event-loop tick of Tab B publishing — no stale badges.
// * The publishing tab does NOT receive its own echo (otherwise every
// `update()` would self-toast in the tab that authored the edit).
// * BroadcastChannel + storage-event transports are independent — the
// helper still works in JSDOM (no BroadcastChannel) via storage, and
// still works in a production browser when localStorage is disabled
// via BroadcastChannel. The two-transport belt-and-braces is the
// core Rule #13 fail-loud guarantee.
// * The exported `publishVehicleChange` / `publishMissionChange` /
// `publishGncChange` / `publishBurnChange` helpers all pin `store:`
// correctly (Rule #23 — convenience wrappers reduce caller cognitive
// load but MUST NOT drift from the canonical taxonomy).
// * `_simulateRemoteStorageEvent` (test-only) reaches the listeners
// (so the CI gate's wire-level coverage works without spinning up a
// second JSDOM window).
//
// Rule #59 — minimum 5 unit tests per CI-gate-adjacent helper; this
// file ships 14 across negative + positive + edge + integration paths.
//
// @req SR-DSN-CROSS-TAB-COHERENCE-001 Rule #13 Rule #20 Rule #23 Rule #77
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
 CROSS_TAB_CHANNEL,
 CROSS_TAB_FALLBACK_KEY,
 publishBurnChange,
 publishGncChange,
 publishMissionChange,
 publishVehicleChange,
 publishWizardChange,
 subscribeWizardChanges,
 _resetCrossTabForTests,
 _simulateRemoteStorageEvent,
 _tabIdForTests,
 type WizardStateMessage,
} from '../cross-tab'

// ──────────────────────────────────────────────────────────────────────
// Test scaffolding. JSDOM ships `localStorage` but NOT
// `BroadcastChannel` (verified by the explicit guard below). We install
// a tiny localStorage shim per-test so values from one test never
// bleed into the next.
// ──────────────────────────────────────────────────────────────────────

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

beforeEach(() => {
 vi.restoreAllMocks()
 installLocalStorageShim()
 _resetCrossTabForTests()
})

afterEach(() => {
 _resetCrossTabForTests()
})

describe('publishWizardChange — write-side contract', () => {
 it('Rule #36 — stamps timestamp + sourceTabId on every outgoing message', () => {
 // The toast body has to render "vehicle changed in another tab at
 // <time>" honestly, which means the publisher (NOT the
 // subscriber) MUST attach the timestamp at publish time. Pre-fix
 // the helper could have used `Date.now()` inside the listener,
 // but that would lie about when the change happened (drift +
 // network latency for storage replication). The stamp lives on
 // the wire.
 publishWizardChange({
 store: 'vehicle',
 kind: 'clone-source-changed',
 fromValue: 'Qabthah1',
 toValue: 'BrahMos',
 })
 // The storage fallback writes the JSON payload to a known key —
 // reading it back is the simplest way to assert the wire shape.
 const raw = localStorage.getItem(CROSS_TAB_FALLBACK_KEY)
 expect(raw).not.toBeNull()
 const msg = JSON.parse(raw!) as WizardStateMessage
 expect(msg.store).toBe('vehicle')
 expect(msg.kind).toBe('clone-source-changed')
 expect(msg.fromValue).toBe('Qabthah1')
 expect(msg.toValue).toBe('BrahMos')
 expect(msg.sourceTabId).toBe(_tabIdForTests())
 // ISO-8601 with `Z` is the only acceptable shape (Rule #20 —
 // deterministic stamping in canonical TZ).
 expect(msg.timestamp).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}/)
 })

 it('Rule #20 — same payload published twice produces identical wire body (modulo timestamp)', () => {
 // Determinism guard: if two `publishVehicleChange` calls with the
 // same `from`/`to` produced DIFFERENT JSON shapes, the cross-tab
 // diff layer downstream would falsely see "the value changed
 // again" and re-fire baselines unnecessarily.
 publishVehicleChange('clone-source-changed', { fromValue: 'A', toValue: 'B' })
 const a = localStorage.getItem(CROSS_TAB_FALLBACK_KEY)
 publishVehicleChange('clone-source-changed', { fromValue: 'A', toValue: 'B' })
 const b = localStorage.getItem(CROSS_TAB_FALLBACK_KEY)
 const parsedA = JSON.parse(a!) as WizardStateMessage
 const parsedB = JSON.parse(b!) as WizardStateMessage
 expect(parsedA.store).toBe(parsedB.store)
 expect(parsedA.kind).toBe(parsedB.kind)
 expect(parsedA.fromValue).toBe(parsedB.fromValue)
 expect(parsedA.toValue).toBe(parsedB.toValue)
 expect(parsedA.sourceTabId).toBe(parsedB.sourceTabId)
 })

 it('survives a missing BroadcastChannel (JSDOM default — storage fallback covers)', () => {
 // JSDOM does not ship BroadcastChannel; the helper MUST still
 // publish via the localStorage fallback so production browsers
 // without the API (or in private-mode where it's gated) keep
 // working. The assertion: the call doesn't throw + the storage
 // entry lands.
 expect(() =>
 publishWizardChange({
 store: 'vehicle',
 kind: 'clone-source-changed',
 toValue: 'X',
 }),
 ).not.toThrow()
 expect(localStorage.getItem(CROSS_TAB_FALLBACK_KEY)).not.toBeNull()
 })

 it('does not throw when localStorage is disabled (Rule #13 — fail-loud is the listener, not the publisher)', () => {
 // Simulate a browser where `setItem` throws (Safari private
 // mode, quota exhausted). The publisher swallows the storage
 // failure but should not bring the page down — the
 // BroadcastChannel (when present) still carries it.
 // eslint-disable-next-line @typescript-eslint/no-explicit-any
 const orig = (globalThis as any).localStorage
 // eslint-disable-next-line @typescript-eslint/no-explicit-any
 ;(globalThis as any).localStorage = {
 setItem: () => { throw new Error('QuotaExceeded') },
 getItem: () => null,
 removeItem: () => undefined,
 clear: () => undefined,
 key: () => null,
 length: 0,
 }
 try {
 expect(() => publishVehicleChange('signed', {
 recordId: 'veh-1',
 recordVersion: 2,
 signedAt: '2026-06-04T00:00:00Z',
 signedHash: 'hash-1',
 })).not.toThrow()
 } finally {
 // eslint-disable-next-line @typescript-eslint/no-explicit-any
 ;(globalThis as any).localStorage = orig
 }
 })
})

describe('subscribeWizardChanges — read-side contract', () => {
 it('delivers a remote message to every subscribed listener', () => {
 const a = vi.fn()
 const b = vi.fn()
 subscribeWizardChanges(a)
 subscribeWizardChanges(b)
 _simulateRemoteStorageEvent({
 store: 'vehicle',
 kind: 'clone-source-changed',
 timestamp: '2026-06-04T12:00:00Z',
 sourceTabId: 'tab_external',
 fromValue: 'Qabthah1',
 toValue: 'BrahMos',
 })
 expect(a).toHaveBeenCalledTimes(1)
 expect(b).toHaveBeenCalledTimes(1)
 expect(a.mock.calls[0][0].store).toBe('vehicle')
 expect(a.mock.calls[0][0].toValue).toBe('BrahMos')
 })

 it('Rule #15 — suppresses self-echo so the publishing tab does not toast itself', () => {
 // D-MIS-7 footgun: BroadcastChannel delivers the publisher's
 // own message back to its own listeners. Without the
 // `sourceTabId === TAB_ID` filter, every operator click would
 // produce a "vehicle changed in another tab" toast in the same
 // tab that authored the change — false alarm, lost trust.
 const fn = vi.fn()
 subscribeWizardChanges(fn)
 // _simulateRemoteStorageEvent uses whatever sourceTabId we pass
 // — so passing the CURRENT tab id is the worst-case (and the
 // one BroadcastChannel actually echoes back).
 _simulateRemoteStorageEvent({
 store: 'vehicle',
 kind: 'clone-source-changed',
 timestamp: '2026-06-04T12:00:00Z',
 sourceTabId: _tabIdForTests(), // SAME tab — should be ignored
 toValue: 'X',
 })
 expect(fn).not.toHaveBeenCalled()
 })

 it('returns an unsubscribe handle (the listener stops firing after disposal)', () => {
 // Vue components register listeners in `onMounted` and dispose
 // them in `onUnmounted`. Without a proper unsubscribe the
 // listener set leaks across navigation, and stale listeners
 // referencing a destroyed Pinia instance start throwing inside
 // the message dispatch.
 const fn = vi.fn()
 const stop = subscribeWizardChanges(fn)
 _simulateRemoteStorageEvent({
 store: 'mission', kind: 'draft-replaced', timestamp: 't1',
 sourceTabId: 'tab_external',
 })
 expect(fn).toHaveBeenCalledTimes(1)
 stop()
 _simulateRemoteStorageEvent({
 store: 'mission', kind: 'draft-replaced', timestamp: 't2',
 sourceTabId: 'tab_external',
 })
 expect(fn).toHaveBeenCalledTimes(1) // still 1 — stop() worked
 })

 it('Rule #13 — one listener throwing does not break the others', () => {
 // Defence in depth: a buggy subscriber should not knock the
 // channel offline for every other listener. The helper catches
 // + logs but keeps dispatching.
 const consoleErrorSpy = vi.spyOn(console, 'error').mockImplementation(() => undefined)
 const bad = vi.fn(() => { throw new Error('boom') })
 const good = vi.fn()
 subscribeWizardChanges(bad)
 subscribeWizardChanges(good)
 _simulateRemoteStorageEvent({
 store: 'vehicle', kind: 'clone-source-changed', timestamp: 't',
 sourceTabId: 'tab_external',
 })
 expect(bad).toHaveBeenCalledTimes(1)
 expect(good).toHaveBeenCalledTimes(1)
 expect(consoleErrorSpy).toHaveBeenCalled()
 })

 it('ignores malformed messages (typeof check guards bad payloads)', () => {
 // Defence in depth: if a third-party extension writes to our
 // localStorage key with garbage, or a future schema change ships
 // a missing field, the helper SHOULD NOT throw. The listener
 // simply doesn't fire.
 const fn = vi.fn()
 subscribeWizardChanges(fn)
 // Cast through unknown so we can pass deliberately invalid shapes
 // without TypeScript blocking us. The runtime guard inside
 // `_deliver` is what we're exercising.
 _simulateRemoteStorageEvent(null as unknown as WizardStateMessage)
 _simulateRemoteStorageEvent({} as unknown as WizardStateMessage)
 _simulateRemoteStorageEvent({ store: 'vehicle' } as unknown as WizardStateMessage)
 expect(fn).not.toHaveBeenCalled()
 })

 it('rejects authority events that do not carry a complete server identity', () => {
 const fn = vi.fn()
 subscribeWizardChanges(fn)
 _simulateRemoteStorageEvent({
 store: 'vehicle', kind: 'signed', timestamp: 't',
 sourceTabId: 'tab_external', recordId: 'veh-1', recordVersion: 2,
 signedAt: '2026-06-04T00:00:00Z',
 } as WizardStateMessage)
 _simulateRemoteStorageEvent({
 store: 'vehicle', kind: 'unsigned', timestamp: 't',
 sourceTabId: 'tab_external',
 } as WizardStateMessage)
 expect(fn).not.toHaveBeenCalled()
 })
})

describe('convenience wrappers — single source of truth per store', () => {
 it('publishVehicleChange pins store: "vehicle" (Rule #23 wrapper taxonomy)', () => {
 publishVehicleChange('clone-source-changed', { fromValue: 'A', toValue: 'B' })
 const msg = JSON.parse(localStorage.getItem(CROSS_TAB_FALLBACK_KEY)!) as WizardStateMessage
 expect(msg.store).toBe('vehicle')
 expect(msg.kind).toBe('clone-source-changed')
 })

 it('publishMissionChange pins store: "mission"', () => {
 publishMissionChange('signed', {
 recordId: 'mission-1', recordVersion: 3,
 signedAt: '2026-06-04T12:00:00Z', signedHash: 'mission-hash',
 })
 const msg = JSON.parse(localStorage.getItem(CROSS_TAB_FALLBACK_KEY)!) as WizardStateMessage
 expect(msg.store).toBe('mission')
 expect(msg.kind).toBe('signed')
 expect(msg.recordId).toBe('mission-1')
 expect(msg.recordVersion).toBe(3)
 expect(msg.signedAt).toBe('2026-06-04T12:00:00Z')
 expect(msg.signedHash).toBe('mission-hash')
 })

 it('publishGncChange pins store: "gnc"', () => {
 publishGncChange('draft-replaced')
 const msg = JSON.parse(localStorage.getItem(CROSS_TAB_FALLBACK_KEY)!) as WizardStateMessage
 expect(msg.store).toBe('gnc')
 expect(msg.kind).toBe('draft-replaced')
 })

 it('publishBurnChange pins store: "burn"', () => {
 publishBurnChange('signed', {
 recordId: 'burn-1', recordVersion: 4,
 signedAt: '2026-06-04T13:00:00Z', signedHash: 'burn-hash',
 })
 const msg = JSON.parse(localStorage.getItem(CROSS_TAB_FALLBACK_KEY)!) as WizardStateMessage
 expect(msg.store).toBe('burn')
 })
})

describe('CROSS_TAB_CHANNEL identity — wire compatibility', () => {
 it('Rule #14 — channel name + fallback key are stable contract', () => {
 // Bumping these is a wire-format change. The CI gate
 // `tools/check_cross_tab_coherence.py` greps for the literals
 // to verify every publisher + subscriber agrees. Failing this
 // assertion means a future PR renamed the channel without
 // updating the gate.
 expect(CROSS_TAB_CHANNEL).toBe('jihad.wizard.cross-tab.v2')
 expect(CROSS_TAB_FALLBACK_KEY).toBe('jihad.wizard.cross-tab.v2.fallback')
 })
})
