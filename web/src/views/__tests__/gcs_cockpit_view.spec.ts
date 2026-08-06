/**
 * R5.14.13 — GcsCockpitView wire-up source-text contracts.
 *
 * After the WS migration, the cockpit:
 *   * subscribes to `useAwarenessStore` on mount + unsubscribes on
 *     unmount (reference-counted so other views can share the socket)
 *   * pushes every reactive `context` change through `store.pushContext`
 *     (server-side classification, not client recompute)
 *   * binds `dominantSeverity` to `awarenessStore.overallSeverity`
 *     directly (no `dominantSeverity()` helper call client-side)
 *   * keeps `useMissionAwareness` only for impact prediction (no WS
 *     surface for impact yet)
 *   * exposes the WS connection state via a `data-testid` chip so the
 *     operator (and E2E suite) can verify live/idle/closed states
 *
 * Strategy: source-text checks (same pattern as
 * `compliance_dashboard.spec.ts`). `@vue/test-utils` is not installed
 * in this repo.
 *
 * @req SR-AWARE-WS-001 SR-AWARE-WS-002
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const VIEW = resolve(__dirname, '..', 'GcsCockpitView.vue')
const MESSAGES = resolve(__dirname, '..', '..', 'i18n', 'messages.ts')

function readView(): string {
  return readFileSync(VIEW, 'utf-8')
}

function readMessages(): string {
  return readFileSync(MESSAGES, 'utf-8')
}

describe('GcsCockpitView — WS store wire-up', () => {
  const src = readView()

  it('imports useAwarenessStore (the WS-backed Pinia store)', () => {
    expect(src).toMatch(/from\s+['"][^'"]*stores\/useAwarenessStore['"]/)
    expect(src).toContain('useAwarenessStore')
  })

  it('keeps useMissionAwareness import for impact prediction', () => {
    // The composable still owns impact polling — no WS surface for
    // impact today. Both APIs coexist on purpose.
    expect(src).toContain('useMissionAwareness')
  })

  it('subscribes to the store on mount + unsubscribes on unmount', () => {
    // `onMounted(() => awarenessStore.subscribe())`. Splitting the
    // assertion keeps the regex tolerant of arrow-fn formatting.
    expect(src).toContain('onMounted')
    expect(src).toContain('awarenessStore.subscribe()')
    // GcsCockpitView has 2 onBeforeUnmount handlers (store unsubscribe
    // + sound bindSeverity teardown).
    expect(src).toContain('onBeforeUnmount')
    expect(src).toContain('awarenessStore.unsubscribe()')
  })

  it('pushes context changes to the WS stream via store.pushContext', () => {
    // The watcher must call pushContext on every reactive context tick;
    // `immediate: true` ensures the first push happens before the WS
    // open event so the connector's queue takes care of buffering.
    expect(src).toContain('awarenessStore.pushContext')
    // `watch(context, ..., { immediate: true, ... })` — verify all 3
    // anchors live in the source somewhere (multi-line tolerant).
    expect(src).toContain('watch(')
    expect(src).toContain('immediate: true')
    expect(src).toContain('deep: true')
  })

  it('dominantSeverity reads directly from store.overallSeverity (Backend-First)', () => {
    // The computed pulls straight from the store — no client-side
    // dominantSeverity() helper call.
    expect(src).toContain('awarenessStore.overallSeverity')
    expect(src).toMatch(/const\s+dominantSeverity\s*=\s*computed\(/)
    // Verify the helper is NOT invoked on a recommendation list
    // (Rule #1 — server is the source of truth for classification).
    expect(src).not.toMatch(/dominantSeverity\([^)]*recommendations/)
  })
})

describe('GcsCockpitView — RecommendationsList wire-up', () => {
  const src = readView()

  it('binds RecommendationsList to awarenessStore.recommendations', () => {
    expect(src).toMatch(
      /<RecommendationsList[\s\S]*?:recommendations="awarenessStore\.recommendations"/,
    )
  })

  it('uses store.isLive (not list length) for the loading flag', () => {
    // `isLive` reflects the WS handshake completion, not just
    // recommendation count — an empty list ≠ "still polling".
    expect(src).toMatch(/:loading="!awarenessStore\.isLive"/)
  })
})

describe('GcsCockpitView — GlanceableStatusBar wire-up', () => {
  const src = readView()

  it('binds GlanceableStatusBar.severity to the computed dominantSeverity', () => {
    expect(src).toMatch(/<GlanceableStatusBar[\s\S]*?:severity="dominantSeverity"/)
  })
})

describe('GcsCockpitView — WS connection-state chip', () => {
  const src = readView()

  it('ships data-testid="awareness-ws-status"', () => {
    expect(src).toContain('data-testid="awareness-ws-status"')
  })

  it('surfaces all 4 connection states (idle / connecting / open / closed)', () => {
    expect(src).toMatch(/connState\s*===\s*'open'/)
    expect(src).toMatch(/connState\s*===\s*'connecting'/)
    expect(src).toMatch(/connState\s*===\s*'closed'/)
    // 'idle' is the default fallback branch (no explicit guard
    // needed) but the template should reference it for clarity.
    expect(src).toContain("'idle'")
  })

  it('surfaces lastError detail when the server pushes a parse error', () => {
    expect(src).toContain('lastError')
    expect(src).toMatch(/awarenessStore\.lastError\.detail/)
  })

  it('shows the monotonic tick counter when the WS is live', () => {
    // Operators use the tick counter to detect frozen streams (no
    // tick advance after several seconds = server stopped pushing).
    expect(src).toMatch(/awarenessStore\.lastTick/)
  })
})

describe('GcsCockpitView — SoundStore severity binding', () => {
  const src = readView()

  it('binds the sound store to the WS-driven dominantSeverity', () => {
    // Pre-R5.14.13: bound to `awareness.dominantSeverity` (composable).
    // Post-R5.14.13: bound to the WS-driven `dominantSeverity` computed
    // so audio cues react in <50 ms instead of the 1 s HTTP window.
    expect(src).toMatch(/bindSeverity\(dominantSeverity\)/)
  })
})

describe('GcsCockpitView — impact prediction stays HTTP (no WS surface)', () => {
  const src = readView()

  it('keeps the impact map bound to the composable result', () => {
    // The impact predictor has no streaming surface — the composable
    // is still the source of truth for `ImpactPredictionMap`.
    expect(src).toMatch(
      /<ImpactPredictionMap[\s\S]*?:impact="awareness\.impact\.value"/,
    )
  })

  it('preserves the composable for impact-only polling', () => {
    // Should NOT have been replaced wholesale with the store.
    expect(src).toMatch(/useMissionAwareness\(context/)
  })
})

describe('GcsCockpitView — bridge daemon health chip (J-R7.39.2, Rule #10/#16 H2)', () => {
  const src = readView()

  it('imports the bridge status client (the real backend consumer)', () => {
    // Closes H2: GET /api/bridge/status finally has an operator-facing
    // consumer. Before this, GcsCockpitView referenced zero bridge code
    // despite bridge.py promising it would light up the indicator.
    expect(src).toMatch(/from\s+['"][^'"]*api\/bridge['"]/)
    expect(src).toContain('fetchBridgeStatus')
  })

  it('polls the status endpoint on a timer + tears it down on unmount', () => {
    expect(src).toContain('refreshBridgeStatus')
    expect(src).toContain('setInterval')
    expect(src).toContain('clearInterval')
  })

  it('ships a data-testid="bridge-status" chip', () => {
    expect(src).toContain('data-testid="bridge-status"')
  })

  it('renders an explicit "unavailable" state on fetch error (Rule #13, no fabrication)', () => {
    // On a network/5xx the chip must surface "unavailable" rather than
    // a fabricated alive/stopped flag (Rule #36 output provenance +
    // Rule #13 fail-loud extended to DAL D).
    expect(src).toContain('bridgeUnavailable')
    expect(src).toContain("t('gcs.bridgeUnavailable')")
    expect(readMessages()).toMatch(/bridge unavailable/i)
  })

  it('reads real BridgeStatus fields only (alive / tick_count / watchdog)', () => {
    // Provenance: every value shown traces to a backend field. No
    // hardcoded literals masquerading as live telemetry.
    expect(src).toMatch(/bridgeStatus\?\.alive/)
    expect(src).toMatch(/bridgeStatus\.tick_count/)
    expect(src).toMatch(/bridgeStatus\.watchdog_tripped/)
  })
})
