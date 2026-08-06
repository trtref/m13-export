/**
 * R5.14 J-R5.14.x — Mission Awareness store.
 *
 * Pinia wrapper around `connectAwarenessWs()`. The store owns:
 *
 *   - the live WS connection lifecycle (`subscribe` / `unsubscribe`)
 *   - the latest recommendation list + server-computed
 *     `overallSeverity` (drop-in for GlanceableStatusBar.severity)
 *   - the latest server-reported error (if any)
 *   - a `lastTick` counter so view code can detect dropped frames
 *
 * Consumer pattern
 * ----------------
 *
 * ```ts
 * const awareness = useAwarenessStore()
 * onMounted(() => awareness.subscribe())
 * onBeforeUnmount(() => awareness.unsubscribe())
 *
 * watchEffect(() => {
 *   awareness.pushContext({
 *     state: liveTelemetry.value,
 *     envelope: missionEnvelope.value,
 *   })
 * })
 * ```
 *
 * Backend-First note: every classification (severity ordering,
 * `overall_severity`, rule list sort order) is computed server-side
 * and arrives in the WS frame. The store NEVER re-classifies — it
 * just forwards.
 *
 * Multi-subscriber discipline: `subscribe()` is reference-counted so
 * two views can share a single connection. The socket only closes
 * when the last subscriber calls `unsubscribe()`.
 *
 * @req SR-AWARE-WS-001
 * @req SR-AWARE-WS-002
 */
import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

import {
  connectAwarenessWs,
  type AwarenessWsError,
  type AwarenessWsHandle,
  type MissionContext,
  type Recommendation,
  type RecommendationsStreamFrame,
  type Severity,
} from '@/api/awareness'

/** Connection-state machine surfaced for UI gating + tests. */
export type AwarenessConnState =
  | 'idle'         // never subscribed (or after a deliberate close)
  | 'connecting'   // socket created, awaiting first frame
  | 'open'         // first frame received, ready to push contexts
  | 'closed'       // dropped — connector is mid-reconnect

export const useAwarenessStore = defineStore('awareness', () => {
  // ── Reactive state ───────────────────────────────────────────────
  const recommendations = ref<Recommendation[]>([])
  const overallSeverity = ref<Severity | null>(null)
  const lastTick = ref<number>(-1)
  const lastError = ref<AwarenessWsError | null>(null)
  const connState = ref<AwarenessConnState>('idle')

  // ── Private lifecycle bookkeeping ───────────────────────────────
  let handle: AwarenessWsHandle | null = null
  let refCount = 0

  // ── Derived ──────────────────────────────────────────────────────
  /** True when the WS connection is open and ready to accept pushes. */
  const isLive = computed(() => connState.value === 'open')

  /** Count of recommendations by severity — useful for badge counters. */
  const counts = computed(() => ({
    critical: recommendations.value.filter((r) => r.severity === 'critical').length,
    warning:  recommendations.value.filter((r) => r.severity === 'warning').length,
    info:     recommendations.value.filter((r) => r.severity === 'info').length,
  }))

  // ── Frame handlers (wired in `subscribe`) ────────────────────────
  function applyFrame(frame: RecommendationsStreamFrame): void {
    // Drop out-of-order frames — server ticks monotonically per
    // connection. (`-1` is the sentinel for "no frame yet".)
    if (frame.tick < lastTick.value) return
    recommendations.value = frame.recommendations
    overallSeverity.value = frame.overall_severity
    lastTick.value = frame.tick
    lastError.value = null
    if (connState.value !== 'open') {
      connState.value = 'open'
    }
  }

  function applyError(err: AwarenessWsError): void {
    lastError.value = err
    // Errors do NOT close the connection; we keep the previous
    // recommendation list (the server's last good state).
  }

  // ── Public actions ───────────────────────────────────────────────

  /**
   * Open a WS connection (reference-counted). Subsequent calls
   * increment the refcount but do not re-open the socket. Returns
   * a no-op when the store is already subscribed.
   */
  function subscribe(): void {
    refCount += 1
    if (handle) return  // already connected (or connecting)

    connState.value = 'connecting'
    handle = connectAwarenessWs({
      onOpen: () => {
        // We move to `open` only after the first real frame arrives —
        // the WebSocket `open` event fires before the server's
        // handshake reply on a busy box. This keeps `isLive` accurate.
      },
      onFrame: applyFrame,
      onError: applyError,
      onClose: () => {
        connState.value = 'closed'
        // Connector handles auto-reconnect; we stay subscribed.
      },
    })
  }

  /**
   * Decrement the refcount; tear down the connection when the last
   * subscriber leaves. Calling on a non-subscribed store is a no-op.
   */
  function unsubscribe(): void {
    if (refCount === 0) return
    refCount -= 1
    if (refCount > 0) return
    handle?.close()
    handle = null
    connState.value = 'idle'
    lastTick.value = -1
  }

  /**
   * Push a context to the server. If the socket is not yet open the
   * connector queues the payload and flushes on the next open event.
   * Calling without first subscribing is a no-op (returns `false`).
   */
  function pushContext(ctx: MissionContext): boolean {
    if (!handle) return false
    handle.send(ctx)
    return true
  }

  /**
   * Clear the local recommendation cache without tearing down the
   * connection. Useful when the cockpit switches missions and wants
   * a clean slate before the first new tick arrives.
   */
  function reset(): void {
    recommendations.value = []
    overallSeverity.value = null
    lastTick.value = -1
    lastError.value = null
  }

  // Internal accessor used by the vitest suite — exposed via the
  // returned object so tests can assert refcount semantics without
  // poking at module-private state.
  function _refCount(): number {
    return refCount
  }

  return {
    // state
    recommendations,
    overallSeverity,
    lastTick,
    lastError,
    connState,
    // derived
    isLive,
    counts,
    // actions
    subscribe,
    unsubscribe,
    pushContext,
    reset,
    // test-only helper
    _refCount,
  }
})
