/**
 * Performance budget monitor — DESIGN_VISION §15.3.
 *
 * Tracks the three metrics that matter most for an aerospace cockpit
 * UI on a laptop GPU:
 *
 *   • FPS — sampled over a 1 s window (rAF cadence)
 *   • Heap — `performance.memory.usedJSHeapSize` if the runtime exposes it
 *   • WebGL contexts — counted at attach time + on every reload
 *
 * The store exposes both raw numbers and a 3-state colour band per
 * metric (`ok` / `warn` / `breach`) so a header badge can summarise
 * the system at a glance. Budgets follow the document:
 *
 *   • FPS:        ok ≥ 55,  warn ≥ 30,  breach < 30
 *   • Heap:       ok ≤ 200 MB, warn ≤ 350 MB, breach > 350 MB
 *   • Contexts:   ok ≤ 2, warn ≤ 4, breach > 4
 *
 * The monitor self-disables when no fields are observed (idle pages
 * don't pay the rAF cost). Components opt-in via `start()` /
 * `stop()`; `useFlightStore` does this automatically when a stream
 * attaches so the live view always shows a budget read-out.
 */
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

const FPS_WINDOW_MS = 1_000
const FPS_OK = 55
const FPS_WARN = 30
const HEAP_OK_BYTES = 200 * 1024 * 1024
const HEAP_WARN_BYTES = 350 * 1024 * 1024
const CTX_OK = 2
const CTX_WARN = 4

export type Band = 'ok' | 'warn' | 'breach' | 'na'

interface MemoryInfo {
  usedJSHeapSize: number
  jsHeapSizeLimit: number
}

export const usePerfStore = defineStore('perf', () => {
  const fps = ref<number | null>(null)
  const heapBytes = ref<number | null>(null)
  const webglContexts = ref<number>(0)
  const enabled = ref(false)

  let frames = 0
  let lastSampleAt = 0
  let rafId = 0

  function loop(t: number) {
    if (!enabled.value) return
    frames += 1
    if (lastSampleAt === 0) lastSampleAt = t
    const elapsed = t - lastSampleAt
    if (elapsed >= FPS_WINDOW_MS) {
      fps.value = (frames * 1000) / elapsed
      frames = 0
      lastSampleAt = t
      // Heap snapshot only on the FPS sample tick to avoid hammering
      // the API (Chrome throttles `performance.memory` reads anyway).
      const mem = (performance as unknown as { memory?: MemoryInfo }).memory
      if (mem) heapBytes.value = mem.usedJSHeapSize
    }
    rafId = requestAnimationFrame(loop)
  }

  function start() {
    if (enabled.value) return
    enabled.value = true
    frames = 0
    lastSampleAt = 0
    countContexts()
    rafId = requestAnimationFrame(loop)
  }

  function stop() {
    enabled.value = false
    if (rafId) cancelAnimationFrame(rafId)
    rafId = 0
  }

  /**
   * Count active WebGL canvases by querying every <canvas>. We can't
   * inspect contexts directly without re-acquiring them, so we use a
   * proxy: any canvas with a non-zero `getContext('webgl' | 'webgl2')`
   * gives us a hit. Idempotent — safe to call repeatedly.
   */
  function countContexts() {
    if (typeof document === 'undefined') return
    let n = 0
    for (const el of Array.from(document.getElementsByTagName('canvas'))) {
      // Don't actually invoke getContext here — it'd allocate a fresh
      // context if one was never grabbed. Instead, check our own
      // `data-webgl` marker, set by panes that own a WebGL view.
      if (el.dataset.webgl === '1') n += 1
    }
    webglContexts.value = n
  }

  // ── Bands ────────────────────────────────────────────────────────────────
  const fpsBand = computed<Band>(() => {
    if (fps.value === null) return 'na'
    if (fps.value >= FPS_OK) return 'ok'
    if (fps.value >= FPS_WARN) return 'warn'
    return 'breach'
  })
  const heapBand = computed<Band>(() => {
    if (heapBytes.value === null) return 'na'
    if (heapBytes.value <= HEAP_OK_BYTES) return 'ok'
    if (heapBytes.value <= HEAP_WARN_BYTES) return 'warn'
    return 'breach'
  })
  const ctxBand = computed<Band>(() => {
    if (webglContexts.value <= CTX_OK) return 'ok'
    if (webglContexts.value <= CTX_WARN) return 'warn'
    return 'breach'
  })

  /**
   * Single rolled-up band: the worst of the three. Useful for the
   * header pill that needs to summarise everything in one colour.
   */
  const overallBand = computed<Band>(() => {
    const order: Band[] = ['breach', 'warn', 'ok', 'na']
    for (const b of order) {
      if (fpsBand.value === b || heapBand.value === b || ctxBand.value === b) return b
    }
    return 'na'
  })

  return {
    fps,
    heapBytes,
    webglContexts,
    enabled,
    fpsBand,
    heapBand,
    ctxBand,
    overallBand,
    start,
    stop,
    countContexts,
  }
})

/**
 * Read-only budget thresholds, exported so tests + UI can render the
 * limits without re-defining them. Keep in sync with §15.3 of
 * DESIGN_VISION.md.
 */
export const PERF_BUDGETS = Object.freeze({
  fpsOk: FPS_OK,
  fpsWarn: FPS_WARN,
  heapOkMB: HEAP_OK_BYTES / 1024 / 1024,
  heapWarnMB: HEAP_WARN_BYTES / 1024 / 1024,
  ctxOk: CTX_OK,
  ctxWarn: CTX_WARN,
})
