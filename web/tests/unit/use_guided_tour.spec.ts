/**
 * `useGuidedTour` composable — unit coverage.
 *
 * Drives the camera + info-card sequencer that powers the Guided Tour
 * on `RocketProductPageView`. Tests use Vue's `effectScope` so the
 * composable's `onBeforeUnmount` cleanup runs deterministically between
 * cases (no leaked `setInterval` handles, no warning spam).
 *
 * Coverage map (≥ 14 tests per the J-R7.21-TOUR acceptance gate):
 *
 *   Initial state:
 *     1.  Composable returns idle state (isActive=false, idx=-1).
 *     2.  totalStops mirrors the hotspot list length.
 *     3.  hasNext / hasPrev are false while inactive.
 *
 *   Activation + bounds:
 *     4.  start() flips isActive=true and pins idx=0 by default.
 *     5.  start(N) resumes from index N (clamped to valid range).
 *     6.  start() refuses when the hotspot list is empty (defensive).
 *     7.  stop() resets isActive + idx + isAutoplaying.
 *
 *   Navigation:
 *     8.  next() advances idx by 1.
 *     9.  next() is a no-op at the last stop (hasNext=false).
 *     10. prev() rewinds idx by 1.
 *     11. prev() is a no-op at idx=0 (hasPrev=false).
 *     12. goTo(idx) jumps to a specific stop; out-of-range clamps.
 *     13. next() / prev() / goTo() are no-ops while inactive.
 *
 *   Autoplay:
 *     14. setAutoplay(true) registers a fake-clock interval and fires
 *         next() on each tick.
 *     15. setAutoplay(true) at the last stop stops autoplay (no loop).
 *     16. stop() while autoplay is running also clears the interval.
 *     17. togglePlay() flips the autoplay flag.
 *     18. setAutoplay(true) while inactive is a defensive no-op.
 *
 *   Reactive guard:
 *     19. Shrinking the hotspot list mid-tour clamps idx back into range.
 *     20. Hotspot list dropping to 0 stops the tour.
 *     21. progressLabel reports "i / N" (1-based) and "" while inactive.
 *
 * @req SR-DSN-TOUR-001
 */
import { describe, expect, it } from 'vitest'
import { effectScope, ref } from 'vue'
import { Vector3 } from 'three'

import {
  useGuidedTour,
  type GuidedTourState,
} from '@/composables/useGuidedTour'
import type { RocketHotspot } from '@/composables/useRocketHotspots'

// ──────────────────────────────────────────────────────────────────────────
// Fixtures
// ──────────────────────────────────────────────────────────────────────────

function makeHotspot(id: string, y = 0): RocketHotspot {
  return {
    id,
    title: `${id} title`,
    detail: `${id} detail`,
    anchorAxialOffset_m: Math.abs(y),
    anchorWorld: new Vector3(0, y, 0),
  }
}

function defaultHotspots(): RocketHotspot[] {
  return [
    makeHotspot('nose', 0.8),
    makeHotspot('avionics', 0.4),
    makeHotspot('motor', -0.2),
    makeHotspot('fins', -0.7),
  ]
}

/**
 * Fake timer clock — returned alongside helpers to advance the clock
 * manually in tests. Mirrors the production `setInterval` shape so the
 * composable cannot tell the difference.
 */
function makeFakeClock() {
  let nextHandle = 1
  const callbacks = new Map<number, () => void>()
  return {
    clock: {
      setInterval(cb: () => void, _ms: number): number {
        const handle = nextHandle++
        callbacks.set(handle, cb)
        return handle
      },
      clearInterval(handle: number): void {
        callbacks.delete(handle)
      },
    },
    /** Synthesise one tick on every active interval. */
    tick(): void {
      for (const cb of [...callbacks.values()]) cb()
    },
    /** How many intervals are currently registered? */
    activeIntervalCount(): number {
      return callbacks.size
    },
  }
}

/**
 * Convenience — run a composable inside an `effectScope` so the
 * `onBeforeUnmount` cleanup fires deterministically when the scope is
 * stopped. Returns the composable result + a `dispose()` helper that
 * the test calls in `afterEach` (or at end of block).
 */
function withScope<T>(
  factory: () => T,
): { result: T; dispose: () => void } {
  const scope = effectScope()
  const result = scope.run(factory) as T
  return { result, dispose: () => scope.stop() }
}

// ──────────────────────────────────────────────────────────────────────────
// Initial state
// ──────────────────────────────────────────────────────────────────────────

describe('useGuidedTour — initial state', () => {
  it('returns idle state (isActive=false, idx=-1)', () => {
    const hotspots = ref(defaultHotspots())
    const { result, dispose } = withScope<GuidedTourState>(() =>
      useGuidedTour(hotspots),
    )
    expect(result.isActive.value).toBe(false)
    expect(result.currentIndex.value).toBe(-1)
    expect(result.isAutoplaying.value).toBe(false)
    expect(result.currentStop.value).toBeNull()
    expect(result.progressLabel.value).toBe('')
    dispose()
  })

  it('totalStops mirrors the hotspot list length', () => {
    const hotspots = ref(defaultHotspots())
    const { result, dispose } = withScope(() => useGuidedTour(hotspots))
    expect(result.totalStops.value).toBe(4)
    hotspots.value = [
      ...defaultHotspots(),
      makeHotspot('canards', 0.6),
    ]
    expect(result.totalStops.value).toBe(5)
    dispose()
  })

  it('hasNext / hasPrev are false while inactive', () => {
    const hotspots = ref(defaultHotspots())
    const { result, dispose } = withScope(() => useGuidedTour(hotspots))
    expect(result.hasNext.value).toBe(false)
    expect(result.hasPrev.value).toBe(false)
    dispose()
  })
})

// ──────────────────────────────────────────────────────────────────────────
// Activation + bounds
// ──────────────────────────────────────────────────────────────────────────

describe('useGuidedTour — activation + bounds', () => {
  it('start() flips isActive=true and pins idx=0 by default', () => {
    const hotspots = ref(defaultHotspots())
    const { result, dispose } = withScope(() => useGuidedTour(hotspots))
    result.start()
    expect(result.isActive.value).toBe(true)
    expect(result.currentIndex.value).toBe(0)
    expect(result.currentStop.value?.id).toBe('nose')
    expect(result.progressLabel.value).toBe('1 / 4')
    dispose()
  })

  it('start(N) resumes from index N (clamped to valid range)', () => {
    const hotspots = ref(defaultHotspots())
    const { result, dispose } = withScope(() => useGuidedTour(hotspots))
    result.start(2)
    expect(result.currentIndex.value).toBe(2)
    expect(result.currentStop.value?.id).toBe('motor')

    result.stop()
    result.start(99) // clamps to last
    expect(result.currentIndex.value).toBe(3)

    result.stop()
    result.start(-5) // clamps to 0
    expect(result.currentIndex.value).toBe(0)
    dispose()
  })

  it('start() refuses when the hotspot list is empty (defensive)', () => {
    const hotspots = ref<RocketHotspot[]>([])
    const { result, dispose } = withScope(() => useGuidedTour(hotspots))
    result.start()
    expect(result.isActive.value).toBe(false)
    expect(result.currentIndex.value).toBe(-1)
    dispose()
  })

  it('stop() resets isActive + idx + isAutoplaying', () => {
    const { clock } = makeFakeClock()
    const hotspots = ref(defaultHotspots())
    const { result, dispose } = withScope(() =>
      useGuidedTour(hotspots, { clock }),
    )
    result.start()
    result.setAutoplay(true)
    expect(result.isAutoplaying.value).toBe(true)
    result.stop()
    expect(result.isActive.value).toBe(false)
    expect(result.currentIndex.value).toBe(-1)
    expect(result.isAutoplaying.value).toBe(false)
    dispose()
  })
})

// ──────────────────────────────────────────────────────────────────────────
// Navigation
// ──────────────────────────────────────────────────────────────────────────

describe('useGuidedTour — navigation', () => {
  it('next() advances idx by 1', () => {
    const hotspots = ref(defaultHotspots())
    const { result, dispose } = withScope(() => useGuidedTour(hotspots))
    result.start()
    result.next()
    expect(result.currentIndex.value).toBe(1)
    result.next()
    expect(result.currentIndex.value).toBe(2)
    dispose()
  })

  it('next() is a no-op at the last stop (hasNext=false)', () => {
    const hotspots = ref(defaultHotspots())
    const { result, dispose } = withScope(() => useGuidedTour(hotspots))
    result.start(3) // last stop
    expect(result.hasNext.value).toBe(false)
    expect(result.isAtLastStop.value).toBe(true)
    result.next()
    expect(result.currentIndex.value).toBe(3) // unchanged
    dispose()
  })

  it('prev() rewinds idx by 1', () => {
    const hotspots = ref(defaultHotspots())
    const { result, dispose } = withScope(() => useGuidedTour(hotspots))
    result.start(2)
    result.prev()
    expect(result.currentIndex.value).toBe(1)
    dispose()
  })

  it('prev() is a no-op at idx=0 (hasPrev=false)', () => {
    const hotspots = ref(defaultHotspots())
    const { result, dispose } = withScope(() => useGuidedTour(hotspots))
    result.start()
    expect(result.hasPrev.value).toBe(false)
    result.prev()
    expect(result.currentIndex.value).toBe(0)
    dispose()
  })

  it('goTo(idx) jumps to a specific stop; out-of-range clamps', () => {
    const hotspots = ref(defaultHotspots())
    const { result, dispose } = withScope(() => useGuidedTour(hotspots))
    result.start()
    result.goTo(2)
    expect(result.currentIndex.value).toBe(2)
    result.goTo(99)
    expect(result.currentIndex.value).toBe(3) // clamped
    result.goTo(-1)
    expect(result.currentIndex.value).toBe(0) // clamped
    dispose()
  })

  it('next() / prev() / goTo() are no-ops while inactive', () => {
    const hotspots = ref(defaultHotspots())
    const { result, dispose } = withScope(() => useGuidedTour(hotspots))
    expect(result.isActive.value).toBe(false)
    result.next()
    result.prev()
    result.goTo(2)
    expect(result.currentIndex.value).toBe(-1)
    expect(result.isActive.value).toBe(false)
    dispose()
  })
})

// ──────────────────────────────────────────────────────────────────────────
// Autoplay
// ──────────────────────────────────────────────────────────────────────────

describe('useGuidedTour — autoplay', () => {
  it('setAutoplay(true) registers an interval and fires next() on each tick', () => {
    const fake = makeFakeClock()
    const hotspots = ref(defaultHotspots())
    const { result, dispose } = withScope(() =>
      useGuidedTour(hotspots, { clock: fake.clock }),
    )
    result.start()
    result.setAutoplay(true)
    expect(result.isAutoplaying.value).toBe(true)
    expect(fake.activeIntervalCount()).toBe(1)

    fake.tick()
    expect(result.currentIndex.value).toBe(1)
    fake.tick()
    expect(result.currentIndex.value).toBe(2)
    dispose()
  })

  it('autoplay halts (no loop) when the playlist reaches its end', () => {
    const fake = makeFakeClock()
    const hotspots = ref(defaultHotspots())
    const { result, dispose } = withScope(() =>
      useGuidedTour(hotspots, { clock: fake.clock }),
    )
    result.start(2) // idx=2, only one stop left
    result.setAutoplay(true)

    fake.tick() // idx → 3 (last)
    expect(result.currentIndex.value).toBe(3)
    expect(result.isAutoplaying.value).toBe(true)

    fake.tick() // last → no-op + autoplay turns off
    expect(result.currentIndex.value).toBe(3)
    expect(result.isAutoplaying.value).toBe(false)
    expect(fake.activeIntervalCount()).toBe(0)
    dispose()
  })

  it('stop() while autoplay is running clears the interval', () => {
    const fake = makeFakeClock()
    const hotspots = ref(defaultHotspots())
    const { result, dispose } = withScope(() =>
      useGuidedTour(hotspots, { clock: fake.clock }),
    )
    result.start()
    result.setAutoplay(true)
    expect(fake.activeIntervalCount()).toBe(1)
    result.stop()
    expect(fake.activeIntervalCount()).toBe(0)
    expect(result.isAutoplaying.value).toBe(false)
    dispose()
  })

  it('togglePlay() flips the autoplay flag', () => {
    const fake = makeFakeClock()
    const hotspots = ref(defaultHotspots())
    const { result, dispose } = withScope(() =>
      useGuidedTour(hotspots, { clock: fake.clock }),
    )
    result.start()
    expect(result.isAutoplaying.value).toBe(false)
    result.togglePlay()
    expect(result.isAutoplaying.value).toBe(true)
    expect(fake.activeIntervalCount()).toBe(1)
    result.togglePlay()
    expect(result.isAutoplaying.value).toBe(false)
    expect(fake.activeIntervalCount()).toBe(0)
    dispose()
  })

  it('setAutoplay(true) while inactive is a defensive no-op', () => {
    const fake = makeFakeClock()
    const hotspots = ref(defaultHotspots())
    const { result, dispose } = withScope(() =>
      useGuidedTour(hotspots, { clock: fake.clock }),
    )
    result.setAutoplay(true)
    expect(result.isAutoplaying.value).toBe(false)
    expect(fake.activeIntervalCount()).toBe(0)
    dispose()
  })

  it('autoplayIntervalMs=0 disables autoplay entirely', () => {
    const fake = makeFakeClock()
    const hotspots = ref(defaultHotspots())
    const { result, dispose } = withScope(() =>
      useGuidedTour(hotspots, { clock: fake.clock, autoplayIntervalMs: 0 }),
    )
    result.start()
    result.setAutoplay(true)
    expect(fake.activeIntervalCount()).toBe(0) // no timer registered
    dispose()
  })
})

// ──────────────────────────────────────────────────────────────────────────
// Reactive guard
// ──────────────────────────────────────────────────────────────────────────

describe('useGuidedTour — reactive guard', () => {
  it('shrinking the hotspot list mid-tour clamps idx back into range', () => {
    const hotspots = ref(defaultHotspots())
    const { result, dispose } = withScope(() => useGuidedTour(hotspots))
    result.start(3)
    expect(result.currentIndex.value).toBe(3)
    // Drop down to 2 hotspots — idx=3 is now out of bounds.
    hotspots.value = hotspots.value.slice(0, 2)
    expect(result.currentIndex.value).toBe(1) // clamped to total-1
    expect(result.currentStop.value?.id).toBe('avionics')
    dispose()
  })

  it('hotspot list dropping to 0 stops the tour', () => {
    const hotspots = ref(defaultHotspots())
    const { result, dispose } = withScope(() => useGuidedTour(hotspots))
    result.start()
    hotspots.value = []
    expect(result.isActive.value).toBe(false)
    expect(result.currentIndex.value).toBe(-1)
    dispose()
  })

  it('progressLabel reports "i / N" (1-based) and "" while inactive', () => {
    const hotspots = ref(defaultHotspots())
    const { result, dispose } = withScope(() => useGuidedTour(hotspots))
    expect(result.progressLabel.value).toBe('')
    result.start()
    expect(result.progressLabel.value).toBe('1 / 4')
    result.next()
    expect(result.progressLabel.value).toBe('2 / 4')
    result.goTo(3)
    expect(result.progressLabel.value).toBe('4 / 4')
    result.stop()
    expect(result.progressLabel.value).toBe('')
    dispose()
  })
})

// ──────────────────────────────────────────────────────────────────────────
// SR anchor — determinism cross-check (Rule #20)
// ──────────────────────────────────────────────────────────────────────────

describe('useGuidedTour — determinism', () => {
  it('SR-DSN-TOUR-001: same sequence of actions yields identical end state', () => {
    // Two independent composable instances. Identical action sequences
    // must produce identical reactive state — autoplay timer + currentIndex
    // are clock-deterministic when the fake clock is injected.
    const fakeA = makeFakeClock()
    const fakeB = makeFakeClock()
    const hotspots = ref(defaultHotspots())
    const a = withScope(() => useGuidedTour(hotspots, { clock: fakeA.clock }))
    const b = withScope(() => useGuidedTour(hotspots, { clock: fakeB.clock }))

    const script = (s: GuidedTourState, fake: ReturnType<typeof makeFakeClock>) => {
      s.start(1)
      s.next()
      s.setAutoplay(true)
      fake.tick()
      s.prev()
    }
    script(a.result, fakeA)
    script(b.result, fakeB)

    expect(a.result.currentIndex.value).toBe(b.result.currentIndex.value)
    expect(a.result.isAutoplaying.value).toBe(b.result.isAutoplaying.value)
    expect(a.result.progressLabel.value).toBe(b.result.progressLabel.value)
    a.dispose()
    b.dispose()
  })
})
