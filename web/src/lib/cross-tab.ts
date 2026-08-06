// SPDX-License-Identifier: Apache-2.0
// web/src/lib/cross-tab.ts
//
// J-R7.RULE77.1 — Cross-Tab Coherence shared helper (Rule #77 founding
// instance). Single source of truth for cross-tab wizard-state
// notifications. Closes D-MIS-7 (Cross-tab race silent state drift).
//
// The scenario the helper was built for
// ----------------------------------------------------------------------
// Tab A: the operator is in the Stage 2 mission wizard. The diff badges
// (`<ModifiedBadge>` + `<PageDiffPanel>`) are computed against the
// recommended_mission baseline of the rocket pinned in
// `useVehicleStore().draft.cloneSource` (= "Qabthah1"). The operator
// has tweaked `target.lat_deg` so the badge shows the field as
// "modified" against the Qabthah1 baseline.
//
// Tab B: a *second* tab opens the Stage 1 vehicle wizard and changes
// `cloneSource` from "Qabthah1" to "BrahMos". Tab B's Pinia store
// updates locally + persists to `localStorage` (the `STORAGE_KEY`).
//
// Tab A pre-fix: the `useVehicleStore` instance there is a *different*
// Pinia singleton (per-tab). Nothing reaches across, the cached
// `draft.cloneSource` in Tab A still reads "Qabthah1", the mission
// baseline stays pointed at Qabthah1, and the badges keep their stale
// shape. The operator's screen now disagrees with the persisted truth
// — and worse, signing the mission in Tab A would seal it against a
// vehicle that the *other* tab has already redefined.
//
// Tab A post-fix (this helper): the moment Tab B's store mutates
// `cloneSource`, the vehicle store there calls `publishVehicleChange`.
// This emits a `vehicle:clone-source-changed` message over the
// `BroadcastChannel` (primary) AND mirrors it into `localStorage`
// (fallback for browsers without the API). Every other tab — including
// the Tab A `useSimulationScenarioStore` / `useGncStore` subscribers + the
// MissionWizardLayout listener — receives the message synchronously and
// invalidates the matching record. The owning store then GETs the exact
// server record before installing any authority-bearing state. Draft-only
// transition details may explain why a baseline refresh was requested, but
// signed / unsigned claims are surfaced only after the GET confirms them.
//
// Why two transports
// ----------------------------------------------------------------------
// `BroadcastChannel` is the right primitive (in-memory, instant,
// no localStorage quota churn) but it is NOT available in JSDOM (the
// vitest default) and lands late in some embedded chrome variants.
// The `storage` event from `localStorage.setItem` is the
// universally-supported fallback — every browser since ~2014 fires it
// on *other* tabs of the same origin when a key changes. Wiring both
// makes the helper work in (a) production browsers (channel wins),
// (b) JSDOM tests (storage event fires when we explicitly stub
// `localStorage` + dispatch `StorageEvent`), and (c) the rare browser
// without `BroadcastChannel` (storage fallback carries it).
//
// Source-tab echo suppression
// ----------------------------------------------------------------------
// Per-tab `TAB_ID` is generated once at module load and tagged on every
// outgoing message. Subscribers compare `msg.sourceTabId !== TAB_ID`
// before invoking listeners — without this guard, Tab B would receive
// its OWN `BroadcastChannel` echo and immediately re-publish, creating
// a feedback loop (each store update triggers a toast in the tab that
// caused it). The `storage` event already only fires on *other* tabs
// so the same guard is defensive there.
//
// Rule alignment
// ----------------------------------------------------------------------
// * Rule #13 — `_listeners` callbacks are wrapped in `try/catch` so a
// single bad subscriber cannot break the channel for everybody else,
// AND the failure is logged loud via `console.error` (the
// post-J-R7.33.x replacement will route to `StructuredLogger`).
// * Rule #20 — `TAB_ID` is the only non-deterministic element, and it
// is opaque + only used to filter self-echoes. Same payload published
// twice produces the same wire bytes.
// * Rule #23 — every consumer (vehicle store, mission store, gnc
// store, mission/gnc/vehicle layouts) imports the SAME `publish*` /
// `subscribe*` pair. No copy-paste, no per-store channel.
// * Rule #36 — the `from_value` / `to_value` payload fields surface
// the actual transition so the toast is honest ("Qabthah1 → BrahMos"
// not "Vehicle changed").
//
// @req SR-DSN-CROSS-TAB-COHERENCE-001 Rule #13 Rule #20 Rule #23 Rule #36 Rule #77

// ──────────────────────────────────────────────────────────────────────
// Channel identity — a single name across all wizards. Bump the suffix
// only if the payload shape changes in a way old subscribers can't
// tolerate (Rule #14 style — new field additive ⇒ no bump; field
// rename / removal ⇒ bump).
// ──────────────────────────────────────────────────────────────────────
export const CROSS_TAB_CHANNEL = 'jihad.wizard.cross-tab.v2' as const

/**
 * The `localStorage` key used by the storage-event fallback transport.
 * Distinct from the BroadcastChannel name so a sniffer trying to read
 * one transport doesn't accidentally capture the other.
 */
export const CROSS_TAB_FALLBACK_KEY = `${CROSS_TAB_CHANNEL}.fallback` as const

// ──────────────────────────────────────────────────────────────────────
// Per-tab id. Used to suppress self-echo: the BroadcastChannel API
// delivers the publisher's own message to its own listeners (unlike
// `storage` which only fires in OTHER tabs). Without this filter the
// publishing tab would observe its own change and surface a toast
// telling the operator their own click happened in "another tab".
// ──────────────────────────────────────────────────────────────────────
const TAB_ID: string = (() => {
 // `crypto.randomUUID` is available in JSDOM since ~v22 and every
 // production browser; the `Date.now()` + Math.random fallback is for
 // the (rare) sandbox without it. Either way, the id is opaque + only
 // ever compared for equality.
 const c = typeof globalThis !== 'undefined' ? (globalThis as { crypto?: { randomUUID?: () => string } }).crypto : undefined
 if (c && typeof c.randomUUID === 'function') {
 try { return `tab_${c.randomUUID()}` } catch { /* fall through */ }
 }
 return `tab_${Date.now()}_${Math.random().toString(36).slice(2, 11)}`
})()

/** Test-only accessor — production code never reads the tab id. */
export function _tabIdForTests(): string { return TAB_ID }

// ──────────────────────────────────────────────────────────────────────
// Message taxonomy. ADD new entries here when a new cross-store
// dependency surfaces. Each entry MUST be paired with a registry row
// in `docs/system/CROSS_TAB_STATE.yaml` so the CI gate
// (`tools/check_cross_tab_coherence.py`) can verify the publisher +
// subscriber pair exists.
// ──────────────────────────────────────────────────────────────────────

function _publishStoreChange(
 store: WizardStoreKind,
 kind: WizardChangeKind,
 payload?: TransitionPayload | SignedTransitionPayload | UnsignedTransitionPayload,
): void {
 const authority = payload as Partial<SignedTransitionPayload> | undefined
 publishWizardChange({
  store,
  kind,
  fromValue: payload?.fromValue,
  toValue: payload?.toValue,
  recordId: authority?.recordId,
  recordVersion: authority?.recordVersion,
  signedAt: authority?.signedAt,
  signedHash: authority?.signedHash,
 })
}

/**
 * Which store the change originated from. Used by subscribers to
 * filter — a mission-store listener only cares about `vehicle` /
 * `mission` messages, not `gnc` / `burn`.
 */
export type WizardStoreKind = 'vehicle' | 'mission' | 'gnc' | 'burn'

/**
 * What kind of change occurred. Subscribers switch on this to decide
 * whether to re-hydrate / refresh / re-fetch.
 *
 * * `clone-source-changed` — `vehicle.draft.cloneSource` mutated.
 * Listeners (`useMissionBaseline` and other clone-source consumers)
 * must invalidate any cached baseline that keyed on the old value.
 * * `physics-lineage-changed` — J-CLONESOURCE-SEMANTIC-SPLIT
 * (2026-06-22). `vehicle.draft.physicsLineage.kind` and/or
 * `representativeId` mutated. Listeners that read `physicsLineage`
 * (post-plan: all 12 downstream consumers) re-resolve their baseline
 * / banner / preset on this event. Fires IN PARALLEL with
 * `clone-source-changed` when the library-clone path runs (both
 * fields atomically updated); fires ALONE when the family-default
 * path runs (cloneSource stays null, only lineage changes). The
 * payload carries `fromValue` / `toValue` as
 * `{kind, representativeId}` snapshots.
 * * `signed` / `unsigned` — the store's `signedAt` flipped. The
 * downstream `useGncStore.upstreamSignedAt` computed reads from
 * `useSimulationScenarioStore().signedAt` + `useVehicleStore().signedAt`, so a
 * cross-tab sign-off in either upstream wizard must reach the GNC
 * layout's banner.
 * * `draft-replaced` — the entire draft was swapped (e.g. record
 * loaded after `verify()`). Forces a full Pinia re-hydration in
 * other tabs that share the storage key.
 */
export type WizardChangeKind =
 | 'clone-source-changed'
 | 'physics-lineage-changed'
 | 'signed'
 | 'unsigned'
 | 'draft-replaced'

type NonAuthorityChangeKind = Exclude<WizardChangeKind, 'signed' | 'unsigned'>

interface TransitionPayload {
 fromValue?: unknown
 toValue?: unknown
}

interface SignedTransitionPayload extends TransitionPayload {
 recordId: string
 recordVersion: number
 signedAt: string
 signedHash: string
}

interface UnsignedTransitionPayload extends TransitionPayload {
 recordId: string
 recordVersion: number
}

type WizardChangeArguments =
 | [kind: 'signed', payload: SignedTransitionPayload]
 | [kind: 'unsigned', payload: UnsignedTransitionPayload]
 | [kind: NonAuthorityChangeKind, payload?: TransitionPayload]

export interface WizardStateMessage {
 /** Which Pinia store mutated. */
 readonly store: WizardStoreKind
 /** What kind of change. */
 readonly kind: WizardChangeKind
 /** ISO-8601 timestamp of the publish (Rule #36 — when did it happen). */
 readonly timestamp: string
 /** Opaque per-tab id so subscribers skip their own echo. */
 readonly sourceTabId: string
 /**
 * Previous value when applicable (e.g. clone-source-changed carries
 * the old cloneSource). Honest provenance for the toast body so
 * the operator sees what actually changed.
 */
 readonly fromValue?: unknown
 /** New value when applicable. */
 readonly toValue?: unknown
 /**
  * Server-owned record identity for authority-bearing transitions.
  * Required for `signed` / `unsigned`; receivers still re-fetch the record
  * and never treat this browser message as signing authority.
  */
 readonly recordId?: string
 /** Server OCC version returned with the authority transition. */
 readonly recordVersion?: number
 /** Server-returned signing instant. Required for `signed`. */
 readonly signedAt?: string
 /** Server-returned artifact hash. Required for `signed`. */
 readonly signedHash?: string
}

// ──────────────────────────────────────────────────────────────────────
// Transport state — module-level singletons (Rule #23 + Rule #45
// allow-listed: this is a thread-local cache for browser transports,
// not certification evidence; the persistent state lives in
// `localStorage` already).
// ──────────────────────────────────────────────────────────────────────

let _channel: BroadcastChannel | null = null
const _listeners = new Set<(msg: WizardStateMessage) => void>()
let _storageWired = false

function _hasBroadcastChannel(): boolean {
 return typeof globalThis !== 'undefined' && typeof (globalThis as { BroadcastChannel?: unknown }).BroadcastChannel === 'function'
}

function _hasLocalStorage(): boolean {
 try {
 return typeof globalThis !== 'undefined' && typeof (globalThis as { localStorage?: Storage }).localStorage !== 'undefined'
 } catch { return false }
}

function _hasWindow(): boolean {
 return typeof globalThis !== 'undefined' && typeof (globalThis as { window?: unknown }).window !== 'undefined' && typeof (globalThis as { addEventListener?: unknown }).addEventListener === 'function'
}

function _ensureChannel(): BroadcastChannel | null {
 if (_channel !== null) return _channel
 if (!_hasBroadcastChannel()) return null
 try {
 _channel = new BroadcastChannel(CROSS_TAB_CHANNEL)
 _channel.onmessage = (event: MessageEvent) => {
 const msg = event.data as WizardStateMessage | null
 _deliver(msg)
 }
 return _channel
 } catch {
 // SecurityError, etc. — fall back to storage event only.
 _channel = null
 return null
 }
}

function _ensureStorageFallback(): void {
 if (_storageWired) return
 if (!_hasWindow()) return
 _storageWired = true
 ;(globalThis as { addEventListener: (type: string, cb: (e: StorageEvent) => void) => void }).addEventListener(
 'storage',
 (event: StorageEvent) => {
 if (event.key !== CROSS_TAB_FALLBACK_KEY) return
 if (!event.newValue) return
 try {
 const msg = JSON.parse(event.newValue) as WizardStateMessage
 _deliver(msg)
 } catch {
 // Malformed payload (shouldn't happen — we control both
 // sides). Surface in dev so the issue is visible.
 // eslint-disable-next-line no-console
 console.warn('[cross-tab] storage fallback delivered malformed payload')
 }
 },
 )
}

function _deliver(msg: WizardStateMessage | null): void {
 if (!msg || typeof msg !== 'object') return
 if (!['vehicle', 'mission', 'gnc', 'burn'].includes(msg.store)) return
 if (!['clone-source-changed', 'physics-lineage-changed', 'signed', 'unsigned', 'draft-replaced'].includes(msg.kind)) return
 if (typeof msg.sourceTabId !== 'string') return
 // A cross-tab notification is not an authority document. Still require the
 // complete server-returned tuple so a receiver can decide whether this event
 // even targets its current record before it performs the authoritative GET.
 if (msg.kind === 'signed') {
  if (typeof msg.recordId !== 'string' || msg.recordId.length === 0) return
  if (!Number.isInteger(msg.recordVersion) || (msg.recordVersion ?? 0) < 1) return
  if (typeof msg.signedAt !== 'string' || msg.signedAt.length === 0) return
  if (typeof msg.signedHash !== 'string' || msg.signedHash.length === 0) return
 }
 if (msg.kind === 'unsigned') {
  if (typeof msg.recordId !== 'string' || msg.recordId.length === 0) return
  if (!Number.isInteger(msg.recordVersion) || (msg.recordVersion ?? 0) < 1) return
 }
 // Self-echo suppression. BroadcastChannel delivers to the publisher;
 // storage event does not, but the check is identical so the helper
 // works the same way regardless of transport.
 if (msg.sourceTabId === TAB_ID) return
 for (const fn of _listeners) {
 try {
 fn(msg)
 } catch (e) {
 // eslint-disable-next-line no-console
 console.error('[cross-tab] listener threw — other subscribers unaffected', e)
 }
 }
}

// ──────────────────────────────────────────────────────────────────────
// Public API — publish + subscribe + per-store convenience wrappers
// ──────────────────────────────────────────────────────────────────────

/**
 * Publish a wizard-state change to every other tab on the same origin.
 *
 * Fire-and-forget. The publisher's own listeners are NOT invoked (the
 * `sourceTabId` filter strips self-echoes). Safe to call from a deep
 * Vue watcher — does not throw on transport failure (BroadcastChannel
 * unavailable / localStorage quota full).
 *
 * Sends over BOTH the BroadcastChannel (when supported) AND the
 * `localStorage` fallback. Sending on both is idempotent: a tab that
 * receives the message twice (once via channel, once via storage)
 * still fires its listeners only based on the latest delivery — the
 * subscriber pattern is "react to a change", not "react to a unique
 * id". Duplicate toasts are not a concern because the listeners
 * themselves coalesce (e.g. the mission baseline's `watch` already
 * dedupes identical `cloneSource` values).
 */
export function publishWizardChange(
 payload: Omit<WizardStateMessage, 'sourceTabId' | 'timestamp'>,
): void {
 const msg: WizardStateMessage = {
 ...payload,
 sourceTabId: TAB_ID,
 timestamp: new Date().toISOString(),
 }
 const ch = _ensureChannel()
 if (ch !== null) {
 try { ch.postMessage(msg) } catch { /* transport hiccup — fallback covers */ }
 }
 if (_hasLocalStorage()) {
 try {
 // Wrapping in JSON + writing the same key on every publish is
 // what triggers the `storage` event in OTHER tabs. We don't
 // remove() — the next publish overwrites + re-triggers.
 ;(globalThis as { localStorage: Storage }).localStorage.setItem(
 CROSS_TAB_FALLBACK_KEY,
 JSON.stringify(msg),
 )
 } catch {
 /* quota exhausted or disabled — channel may still cover */
 }
 }
}

/**
 * Subscribe to wizard-state changes from OTHER tabs. The callback
 * receives every published message except those originating from the
 * current tab.
 *
 * Returns an unsubscribe function — call it from a Vue `onUnmounted`
 * to avoid leaking listeners across component lifecycles (esp.
 * important for test isolation — the singleton listener set persists
 * across `setActivePinia(createPinia())` resets).
 *
 * Idempotent: registering the same callback reference twice still
 * registers once (Set semantics).
 */
export function subscribeWizardChanges(
 fn: (msg: WizardStateMessage) => void,
): () => void {
 _ensureChannel()
 _ensureStorageFallback()
 _listeners.add(fn)
 return () => {
 _listeners.delete(fn)
 }
}

// ──────────────────────────────────────────────────────────────────────
// Convenience wrappers — one per store. The wrappers exist so each
// caller stays close to its domain language ("a vehicle change") and
// the CI gate has a single grep target per cross-store dependency.
// ──────────────────────────────────────────────────────────────────────

/**
 * Vehicle store helper — publish a `vehicle:<kind>` event. Called from
 * `useVehicleStore.update()` (clone-source change), `signDraftServer`
 * (signed), and `reset()` (unsigned + draft-replaced).
 */
export function publishVehicleChange(
 ...[kind, payload]: WizardChangeArguments
): void {
 _publishStoreChange('vehicle', kind, payload)
}

/** Mission store helper — same shape as vehicle. */
export function publishMissionChange(
 ...[kind, payload]: WizardChangeArguments
): void {
 _publishStoreChange('mission', kind, payload)
}

/** GNC store helper. */
export function publishGncChange(
 ...[kind, payload]: WizardChangeArguments
): void {
 _publishStoreChange('gnc', kind, payload)
}

/** Burn store helper. */
export function publishBurnChange(
 ...[kind, payload]: WizardChangeArguments
): void {
 _publishStoreChange('burn', kind, payload)
}

// ──────────────────────────────────────────────────────────────────────
// Test-only helpers. NEVER call from production code.
// ──────────────────────────────────────────────────────────────────────

/**
 * Reset the singleton transport + listeners. The vitest `beforeEach`
 * should call this so a stale BroadcastChannel listener from one test
 * doesn't fire callbacks in the next.
 */
export function _resetCrossTabForTests(): void {
 if (_channel !== null) {
 try { _channel.close() } catch { /* no-op */ }
 _channel = null
 }
 _listeners.clear()
 _storageWired = false
 if (_hasLocalStorage()) {
 try {
 ;(globalThis as { localStorage: Storage }).localStorage.removeItem(CROSS_TAB_FALLBACK_KEY)
 } catch { /* ignore */ }
 }
}

/**
 * Simulate a storage event from "another tab". Tests use this to
 * verify the storage-fallback delivery path without spinning up a
 * second jsdom window. The `sourceTabId` MUST differ from the current
 * tab's id or the message will be filtered as self-echo (use
 * `_tabIdForTests()` to negate; tests typically pass a synthetic
 * `"tab_external"` and assert the listener fires).
 */
export function _simulateRemoteStorageEvent(msg: WizardStateMessage): void {
 _deliver(msg)
}
