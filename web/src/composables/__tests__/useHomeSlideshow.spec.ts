// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-HOME-HORIZONTAL-NAV (2026-06-08) — vitest unit suite for the
// homepage horizontal-slideshow composable.
//
// Founding context
// ────────────────
// The operator asked for the homepage's vertical scroll to be removed
// and replaced with a button that slides the layout to the right.
// `useHomeSlideshow` owns the slide-index state, the body-scroll lock,
// and the keyboard handler.  This suite pins the contracts the HomeView
// renderer relies on so a future refactor that breaks one of them is
// caught at the composable boundary (and not at the rendered DOM).
//
// Tests cover:
//   1. initial state: index=0, canPrev=false, canNext=true, isFirst=true
//   2. next() advances by 1; stops at total-1
//   3. prev() retreats by 1; stops at 0
//   4. goto(i) clamps to [0, total-1] and rejects NaN/-Infinity
//   5. canPrev/canNext + isFirst/isLast track the boundaries
//   6. body scroll is locked on mount and restored on unmount
//   7. ArrowRight / PageDown / End advance via window keydown
//   8. ArrowLeft / PageUp / Home retreat via window keydown
//   9. keydown is ignored when an INPUT / TEXTAREA / SELECT /
//      contentEditable element is the event target
//  10. invalid total clamps to 1; invalid initial clamps to [0, total-1]
//
// The composable registers `onMounted`/`onBeforeUnmount`, so a real
// component context is needed for the lifecycle hooks to fire — we use
// the same `defineComponent` + `@vue/test-utils mount` pattern as
// `useWizardEntryPoint.spec.ts`.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, h, nextTick, type Ref } from 'vue'
import { mount, type VueWrapper } from '@vue/test-utils'

import { useHomeSlideshow, type HomeSlideshowOptions } from '../useHomeSlideshow'

/** Type of the value the host component exposes. */
type SlideshowHandle = ReturnType<typeof useHomeSlideshow>

let wrapper: VueWrapper | null = null
// The Host writes the freshly-created handle into this slot so the test
// can read the raw refs without Vue 3's setup-proxy auto-unwrap. Using
// a module-level variable mirrors the pattern from
// `useWizardEntryPoint.spec.ts` (the `descriptor()` helper there reads
// from `wrapper.vm.entry` which has the same proxy-unwrap concern).
let lastHandle: SlideshowHandle | null = null

function mountHost(opts: HomeSlideshowOptions): SlideshowHandle {
  const Host = defineComponent({
    name: 'UseHomeSlideshowHost',
    setup() {
      const handle = useHomeSlideshow(opts)
      lastHandle = handle
      return () => h('div')
    },
  })
  wrapper = mount(Host)
  if (!lastHandle) {
    throw new Error('useHomeSlideshow host failed to expose the handle')
  }
  return lastHandle
}

beforeEach(() => {
  // Reset the document scroll state so the lock/unlock assertions are
  // independent of test order.
  document.documentElement.style.overflow = ''
  document.body.style.overflow = ''
})

afterEach(() => {
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
  lastHandle = null
})

describe('useHomeSlideshow — initial state + boundaries', () => {
  it('starts at index 0 with prev disabled + next enabled', () => {
    const s = mountHost({ total: 6 })
    expect(s.index.value).toBe(0)
    expect(s.total).toBe(6)
    expect(s.canPrev.value).toBe(false)
    expect(s.canNext.value).toBe(true)
    expect(s.isFirst.value).toBe(true)
    expect(s.isLast.value).toBe(false)
  })

  it('honors a valid initial within range', () => {
    const s = mountHost({ total: 6, initial: 3 })
    expect(s.index.value).toBe(3)
    expect(s.canPrev.value).toBe(true)
    expect(s.canNext.value).toBe(true)
  })

  it('clamps an out-of-range initial high', () => {
    const high = mountHost({ total: 6, initial: 99 })
    expect(high.index.value).toBe(5)
    expect(high.isLast.value).toBe(true)
    expect(high.canNext.value).toBe(false)
  })

  it('clamps an out-of-range initial low', () => {
    const low = mountHost({ total: 6, initial: -7 })
    expect(low.index.value).toBe(0)
    expect(low.isFirst.value).toBe(true)
  })

  it('clamps an invalid total to at least 1', () => {
    const s = mountHost({ total: 0 })
    expect(s.total).toBe(1)
    expect(s.canNext.value).toBe(false)
    expect(s.isLast.value).toBe(true)
    expect(s.isFirst.value).toBe(true)
  })
})

describe('useHomeSlideshow — navigation helpers', () => {
  it('next() advances by 1 and stops at total-1', () => {
    const s = mountHost({ total: 3 })
    expect(s.direction.value).toBe(0)
    s.next()
    expect(s.index.value).toBe(1)
    expect(s.direction.value).toBe(1)
    s.next()
    expect(s.index.value).toBe(2)
    expect(s.direction.value).toBe(1)
    expect(s.isLast.value).toBe(true)
    // Stops at the last slide — no wraparound.
    s.next()
    expect(s.index.value).toBe(2)
    expect(s.direction.value).toBe(1)
  })

  it('prev() retreats by 1 and stops at 0', () => {
    const s = mountHost({ total: 3, initial: 2 })
    s.prev()
    expect(s.index.value).toBe(1)
    expect(s.direction.value).toBe(-1)
    s.prev()
    expect(s.index.value).toBe(0)
    expect(s.direction.value).toBe(-1)
    expect(s.isFirst.value).toBe(true)
    // Stops at the first slide — no wraparound.
    s.prev()
    expect(s.index.value).toBe(0)
    expect(s.direction.value).toBe(-1)
  })

  it('goto(i) clamps to [0, total-1] and ignores non-finite input', () => {
    const s = mountHost({ total: 4 })
    s.goto(2)
    expect(s.index.value).toBe(2)
    expect(s.direction.value).toBe(1)
    s.goto(99)
    expect(s.index.value).toBe(3)
    expect(s.direction.value).toBe(1)
    s.goto(-5)
    expect(s.index.value).toBe(0)
    expect(s.direction.value).toBe(-1)
    s.goto(0)
    expect(s.index.value).toBe(0)
    expect(s.direction.value).toBe(0)
    s.goto(Number.NaN)
    // NaN is ignored — index stays at the previous value (0).
    expect(s.index.value).toBe(0)
    expect(s.direction.value).toBe(0)
    s.goto(Number.POSITIVE_INFINITY)
    expect(s.index.value).toBe(0)
    expect(s.direction.value).toBe(0)
  })
})

describe('useHomeSlideshow — body scroll lock lifecycle', () => {
  it('locks document + body overflow on mount and restores on unmount', () => {
    document.documentElement.style.overflow = 'auto'
    document.body.style.overflow = 'visible'

    mountHost({ total: 3 })

    expect(document.documentElement.style.overflow).toBe('hidden')
    expect(document.body.style.overflow).toBe('hidden')

    wrapper!.unmount()
    wrapper = null

    expect(document.documentElement.style.overflow).toBe('auto')
    expect(document.body.style.overflow).toBe('visible')
  })
})

describe('useHomeSlideshow — keyboard navigation', () => {
  function fireKey(key: string, target: EventTarget = window) {
    const event = new KeyboardEvent('keydown', {
      key,
      bubbles: true,
      cancelable: true,
    })
    target.dispatchEvent(event)
    return event
  }

  it('ArrowRight / PageDown advance', async () => {
    const s = mountHost({ total: 4 })
    fireKey('ArrowRight')
    await nextTick()
    expect(s.index.value).toBe(1)
    fireKey('PageDown')
    await nextTick()
    expect(s.index.value).toBe(2)
  })

  it('ArrowLeft / PageUp retreat', async () => {
    const s = mountHost({ total: 4, initial: 3 })
    fireKey('ArrowLeft')
    await nextTick()
    expect(s.index.value).toBe(2)
    fireKey('PageUp')
    await nextTick()
    expect(s.index.value).toBe(1)
  })

  it('Home / End jump to the boundaries', async () => {
    const s = mountHost({ total: 5, initial: 2 })
    fireKey('End')
    await nextTick()
    expect(s.index.value).toBe(4)
    fireKey('Home')
    await nextTick()
    expect(s.index.value).toBe(0)
  })

  it('ignores keydown when the target is an editable field', async () => {
    const s = mountHost({ total: 3 })
    const input = document.createElement('input')
    document.body.appendChild(input)
    try {
      input.focus()
      fireKey('ArrowRight', input)
      await nextTick()
      // Index stays put — the operator was typing.
      expect(s.index.value).toBe(0)
    } finally {
      document.body.removeChild(input)
    }
  })

  it('detaches the keyboard handler on unmount', async () => {
    const s = mountHost({ total: 3 })
    fireKey('ArrowRight')
    await nextTick()
    expect(s.index.value).toBe(1)

    // Capture the index ref so we can read it post-unmount; the
    // composable handle itself is still valid even after the host
    // component goes away (the reactive refs survive).
    const indexRef: Ref<number> = s.index as Ref<number>

    wrapper!.unmount()
    wrapper = null

    fireKey('ArrowRight')
    await nextTick()
    // Stays at 1 — the listener is gone.
    expect(indexRef.value).toBe(1)
  })
})
