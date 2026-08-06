// SPDX-License-Identifier: Apache-2.0
//
// useGuidedTour.ts — Sequencer composable that drives the camera tween +
// info-card overlay across an ordered list of `RocketHotspot` stops.
//
// CATEGORY: design_only (DAL D — review/showcase UX).
//
// Behaviour summary:
//   - `start()` enters tour mode and pins the focus on stop #0.
//   - `next()` / `prev()` advance / rewind one stop. Out-of-bounds calls
//     clamp at [0, total-1] so a parent that fires repeated `next()` on
//     a "Next" button does not crash at the end.
//   - `goTo(index)` jumps directly to a specific stop (used when the user
//     clicks a hotspot dot mid-tour — the tour absorbs the click and
//     continues from that stop).
//   - `stop()` exits tour mode and clears `currentStop`.
//   - `togglePlay()` flips autoplay; while autoplay is on, a setInterval
//     timer fires `next()` every `autoplayIntervalMs`. The timer is
//     properly canceled on unmount, on stop(), and on tour reaching its
//     last stop (no infinite loop).
//
// Determinism contract (Rule #20):
//   - The composable holds NO clock-driven state in the reactive payload
//     (`currentStop` is purely a function of `currentIndex` and the
//     `hotspots` input). Autoplay is timer-driven but the timer only
//     fires `next()`, which mutates `currentIndex` — never wallclock-
//     dependent values. Replay determinism via `setUnitTestClock()`:
//     the spec injects a fake timer source so the test does not race
//     a real 4.5 s autoplay interval.
//
// @req SR-DSN-TOUR-001

import {
  computed,
  onScopeDispose,
  ref,
  watch,
  type ComputedRef,
  type Ref,
} from 'vue'

import type { RocketHotspot } from '@/composables/useRocketHotspots'

// ──────────────────────────────────────────────────────────────────────────
// Public types
// ──────────────────────────────────────────────────────────────────────────

export interface UseGuidedTourOptions {
  /**
   * Milliseconds the autoplay timer waits between advances. Default 4500 ms
   * = enough for the 1.2 s camera tween + 300 ms info-card slide-in + ~3 s
   * of reading time per the ROCKET_3D_PLAN §8 storyboard. Setting `0`
   * disables autoplay entirely (manual Prev/Next only).
   */
  autoplayIntervalMs?: number
  /**
   * Test seam — inject a fake `setInterval` / `clearInterval` pair so the
   * spec can step the autoplay clock deterministically. The real timer
   * source (`window.setInterval`) is used in production.
   */
  clock?: {
    setInterval: (cb: () => void, ms: number) => number
    clearInterval: (handle: number) => void
  }
}

export interface GuidedTourState {
  /** True iff the tour is currently active (after `start()`, before `stop()`). */
  isActive: Ref<boolean>
  /** True iff autoplay is running. Always false while `!isActive`. */
  isAutoplaying: Ref<boolean>
  /** Current stop index (0-based). -1 while inactive. */
  currentIndex: Ref<number>
  /** Total number of stops (live, reactive to `hotspots`). */
  totalStops: ComputedRef<number>
  /** The currently active hotspot, or `null` when inactive / out-of-bounds. */
  currentStop: ComputedRef<RocketHotspot | null>
  /** 1-based human readable progress (e.g. "3 / 6"). */
  progressLabel: ComputedRef<string>
  /** True iff `next()` would advance (i.e. currentIndex < total - 1). */
  hasNext: ComputedRef<boolean>
  /** True iff `prev()` would rewind (i.e. currentIndex > 0). */
  hasPrev: ComputedRef<boolean>
  /** True iff the current stop is the LAST one in the playlist. */
  isAtLastStop: ComputedRef<boolean>

  // ── Actions ──
  /** Enter tour mode. Resumes from `resumeIndex` if provided, else 0. */
  start(resumeIndex?: number): void
  /** Exit tour mode + clear autoplay timer. */
  stop(): void
  /** Advance one stop. No-op at end of playlist. */
  next(): void
  /** Rewind one stop. No-op at start of playlist. */
  prev(): void
  /** Jump to an arbitrary stop index. Clamps to valid range. */
  goTo(index: number): void
  /** Flip autoplay on/off. Only takes effect while `isActive === true`. */
  togglePlay(): void
  /** Force autoplay on / off explicitly. */
  setAutoplay(enabled: boolean): void
}

// ──────────────────────────────────────────────────────────────────────────
// Constants
// ──────────────────────────────────────────────────────────────────────────

/**
 * Default delay between automatic advances. Calibrated against the camera
 * tween (1.2 s, see `RocketComposer::PRESET_TWEEN_MS`) + the info-card
 * 300 ms slide-in + a comfortable ~3 s read time. Below ~3 s the operator
 * cannot finish reading the capability bullets before the camera pulls
 * away to the next stop.
 */
export const DEFAULT_AUTOPLAY_INTERVAL_MS = 4500

// ──────────────────────────────────────────────────────────────────────────
// Internal helpers
// ──────────────────────────────────────────────────────────────────────────

function clamp(value: number, min: number, max: number): number {
  if (max < min) return min
  if (value < min) return min
  if (value > max) return max
  return value
}

// ──────────────────────────────────────────────────────────────────────────
// Composable
// ──────────────────────────────────────────────────────────────────────────

/**
 * @req SR-DSN-TOUR-001
 */
export function useGuidedTour(
  hotspots: Ref<RocketHotspot[]> | ComputedRef<RocketHotspot[]>,
  options: UseGuidedTourOptions = {},
): GuidedTourState {
  const autoplayIntervalMs = Math.max(
    0,
    options.autoplayIntervalMs ?? DEFAULT_AUTOPLAY_INTERVAL_MS,
  )
  // Default to the global `setInterval` / `clearInterval` pair. The test
  // spec injects a fake clock so it can step time without sleeping.
  // `globalThis.setInterval` is preferred over bare `setInterval` so
  // Node + browser environments both resolve cleanly.
  const clock = options.clock ?? {
    setInterval: (cb, ms) =>
       
      globalThis.setInterval(cb, ms) as unknown as number,
    clearInterval: (handle) => globalThis.clearInterval(handle),
  }

  const isActive = ref(false)
  const isAutoplaying = ref(false)
  const currentIndex = ref(-1)

  let autoplayHandle: number | null = null

  // ── Computeds ──
  const totalStops = computed(() => hotspots.value.length)

  const currentStop = computed<RocketHotspot | null>(() => {
    if (!isActive.value) return null
    const idx = currentIndex.value
    const list = hotspots.value
    if (idx < 0 || idx >= list.length) return null
    return list[idx]
  })

  const progressLabel = computed(() => {
    if (!isActive.value) return ''
    const total = totalStops.value
    if (total === 0) return ''
    // 1-based display: stop 0 → "1 / N"
    const oneBased = clamp(currentIndex.value, 0, total - 1) + 1
    return `${oneBased} / ${total}`
  })

  const hasNext = computed(() => {
    if (!isActive.value) return false
    return currentIndex.value < totalStops.value - 1
  })

  const hasPrev = computed(() => {
    if (!isActive.value) return false
    return currentIndex.value > 0
  })

  const isAtLastStop = computed(() => {
    if (!isActive.value || totalStops.value === 0) return false
    return currentIndex.value === totalStops.value - 1
  })

  // ── Autoplay timer management ──
  function ensureAutoplayTimer(): void {
    if (autoplayHandle !== null) return
    if (autoplayIntervalMs <= 0) return
    autoplayHandle = clock.setInterval(() => {
      // Advance one stop. If we hit the end, stop autoplay (do NOT loop —
      // looping confuses operators who took their hands off the keyboard
      // expecting "done" semantics).
      if (!isActive.value) {
        clearAutoplayTimer()
        return
      }
      if (hasNext.value) {
        next()
      } else {
        // End of playlist — pause autoplay, keep tour active so the
        // operator sees the last card until they explicitly Stop.
        isAutoplaying.value = false
        clearAutoplayTimer()
      }
    }, autoplayIntervalMs)
  }

  function clearAutoplayTimer(): void {
    if (autoplayHandle !== null) {
      clock.clearInterval(autoplayHandle)
      autoplayHandle = null
    }
  }

  // ── Actions ──
  function start(resumeIndex = 0): void {
    if (totalStops.value === 0) {
      // Defensive — refuse to enter tour mode with zero stops, otherwise
      // the operator sees an empty card with no way out.
      return
    }
    isActive.value = true
    currentIndex.value = clamp(resumeIndex, 0, totalStops.value - 1)
  }

  function stop(): void {
    isActive.value = false
    isAutoplaying.value = false
    currentIndex.value = -1
    clearAutoplayTimer()
  }

  function next(): void {
    if (!isActive.value) return
    if (!hasNext.value) return
    currentIndex.value = clamp(currentIndex.value + 1, 0, totalStops.value - 1)
  }

  function prev(): void {
    if (!isActive.value) return
    if (!hasPrev.value) return
    currentIndex.value = clamp(currentIndex.value - 1, 0, totalStops.value - 1)
  }

  function goTo(index: number): void {
    if (!isActive.value) return
    if (totalStops.value === 0) return
    currentIndex.value = clamp(index, 0, totalStops.value - 1)
  }

  function setAutoplay(enabled: boolean): void {
    if (!isActive.value) {
      // Defensive — autoplay only makes sense in active mode.
      isAutoplaying.value = false
      clearAutoplayTimer()
      return
    }
    isAutoplaying.value = enabled
    if (enabled) {
      ensureAutoplayTimer()
    } else {
      clearAutoplayTimer()
    }
  }

  function togglePlay(): void {
    setAutoplay(!isAutoplaying.value)
  }

  // Defensive — if the operator stops the tour by external means
  // (e.g. closing the modal), make sure the timer is cleared so we
  // don't leak setInterval handles past unmount.
  //
  // `flush: 'sync'` is intentional here: the cleanup MUST run in the
  // same reactivity epoch as the `isActive` mutation, otherwise the
  // setInterval handle survives a micro-task tick during which it
  // could fire `next()` on an already-stopped tour.
  watch(
    isActive,
    (active) => {
      if (!active) {
        isAutoplaying.value = false
        clearAutoplayTimer()
      }
    },
    { flush: 'sync' },
  )

  // Reactive hotspots length guard — if the upstream hotspot list shrinks
  // mid-tour (e.g. canard removed from spec), clamp `currentIndex` back
  // into range so `currentStop` does not point to undefined.
  //
  // `flush: 'sync'` keeps the clamp immediate so the next render frame
  // never observes an out-of-bounds `currentIndex` (defensive — avoids
  // an `Array[invalid]` undefined leak into the template).
  watch(
    totalStops,
    (total) => {
      if (!isActive.value) return
      if (total === 0) {
        stop()
        return
      }
      if (currentIndex.value >= total) {
        currentIndex.value = total - 1
      }
    },
    { flush: 'sync' },
  )

  // `onScopeDispose` works in BOTH component and standalone `effectScope`
  // contexts, unlike `onBeforeUnmount` which requires a setup() context.
  // Tests use `effectScope` to exercise the composable without a Vue
  // component — this keeps the cleanup hook deterministic in both worlds.
  onScopeDispose(() => {
    clearAutoplayTimer()
  })

  return {
    isActive,
    isAutoplaying,
    currentIndex,
    totalStops,
    currentStop,
    progressLabel,
    hasNext,
    hasPrev,
    isAtLastStop,
    start,
    stop,
    next,
    prev,
    goTo,
    togglePlay,
    setAutoplay,
  }
}
