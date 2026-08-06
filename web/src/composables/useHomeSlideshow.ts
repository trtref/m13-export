import { computed, onBeforeUnmount, onMounted, ref, type Ref } from 'vue'
import { useBodyScrollLock } from './useBodyScrollLock'

export interface HomeSlideshowOptions {
  /** Total number of slides (positive integer, ≥ 1). */
  total: number
  /** Initial active slide index (defaults to 0). Clamped to [0, total-1]. */
  initial?: number
}

export type HomeSlideDirection = -1 | 0 | 1

/**
 * Horizontal-slideshow state machine for the homepage.
 *
 * Founding context — J-HOME-HORIZONTAL-NAV (2026-06-08)
 * ──────────────────────────────────────────────────────
 * The operator asked for the homepage's vertical scroll to be removed
 * entirely. Instead of scrolling DOWN to see §1.5/§2/§3/§4/§5, the
 * operator now clicks a "next" button that slides the layout to the
 * RIGHT to reveal the next section. Reading: «لا اريدها ان تكون قابلة
 * للتمرير للاسفل يكون هناك زر عند الضغط عليه ننتقل الى اليمين لكل ما
 * يتم تمريره للاسفل».
 *
 * This composable owns:
 *   1. The active slide index (`index`, 0..total-1) and helpers to
 *      move (`next`, `prev`, `goto`).
 *   2. Disabled-state predicates (`canPrev`, `canNext`, `isFirst`,
 *      `isLast`) so the consumer can drive button states + Rule #56
 *      label semantics without re-computing.
 *   3. A keyboard handler bound to `window` while the consumer is
 *      mounted: ArrowRight / PageDown / End / ArrowLeft / PageUp /
 *      Home. Inputs (form fields + contentEditable) are skipped so
 *      typing inside a future entry-card input doesn't hijack the
 *      slide.
 *   4. A body-scroll lock applied on mount and restored on unmount —
 *      this is what materially enforces "no vertical scroll" on the
 *      homepage. Without it a stray wheel/touch event on the inner
 *      slide could leak past the locked-viewport contract. Previous
 *      overflow values are captured + restored, so navigating away
 *      from the home route does not bleed `overflow: hidden` into
 *      the wizard / library pages.
 *
 * Direction note — the slideshow track itself is laid out in a fixed
 * LTR sequence (slide 0 on the left, slide N on the right) regardless
 * of the document direction. That matches the operator's explicit
 * "ننتقل الى اليمين" (move to the right) wording and keeps the visual
 * model identical between EN and AR — the chrome arrows still point
 * right for "advance" because that's the physical direction the
 * content moves toward.
 *
 * Returned API stays minimal so HomeView.vue is a thin renderer over
 * the composable's state — same shape as `useScrollReveal` for consistency.
 */
export function useHomeSlideshow(opts: HomeSlideshowOptions): {
  index: Readonly<Ref<number>>
  direction: Readonly<Ref<HomeSlideDirection>>
  total: number
  canNext: Readonly<Ref<boolean>>
  canPrev: Readonly<Ref<boolean>>
  isFirst: Readonly<Ref<boolean>>
  isLast: Readonly<Ref<boolean>>
  next: () => void
  prev: () => void
  goto: (i: number) => void
} {
  const total = Math.max(1, Math.trunc(opts.total))
  const initial = Math.min(Math.max(0, Math.trunc(opts.initial ?? 0)), total - 1)
  const index = ref(initial)
  const direction = ref<HomeSlideDirection>(0)

  const canPrev = computed(() => index.value > 0)
  const canNext = computed(() => index.value < total - 1)
  const isFirst = computed(() => index.value === 0)
  const isLast = computed(() => index.value === total - 1)

  function setIndex(nextIndex: number): void {
    if (nextIndex === index.value) {
      direction.value = 0
      return
    }
    direction.value = nextIndex > index.value ? 1 : -1
    index.value = nextIndex
  }

  function next(): void {
    if (canNext.value) setIndex(index.value + 1)
  }
  function prev(): void {
    if (canPrev.value) setIndex(index.value - 1)
  }
  function goto(i: number): void {
    if (!Number.isFinite(i)) return
    setIndex(Math.min(Math.max(0, Math.trunc(i)), total - 1))
  }

  // ─── Body scroll lock ─────────────────────────────────────────────
  // Delegated to the shared `useBodyScrollLock` composable so the
  // homepage slideshow + the library paginator (J-LIBRARY-PAGINATED-
  // GRID, 2026-06-08) lock + restore the document overflow through
  // the same audited path (Rule #23 single source of truth). The
  // TopNav is `position: fixed` so the lock does not hide the nav.
  useBodyScrollLock()

  // ─── Keyboard navigation ──────────────────────────────────────────
  // ArrowRight / PageDown / End  → advance
  // ArrowLeft  / PageUp   / Home → retreat
  // Inputs are skipped (operator may type into an entry-card field).
  function onKeydown(e: KeyboardEvent): void {
    const target = e.target as HTMLElement | null
    if (
      target &&
      (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT' || target.isContentEditable)
    ) {
      return
    }
    switch (e.key) {
      case 'ArrowRight':
      case 'PageDown':
        e.preventDefault()
        next()
        break
      case 'ArrowLeft':
      case 'PageUp':
        e.preventDefault()
        prev()
        break
      case 'Home':
        e.preventDefault()
        goto(0)
        break
      case 'End':
        e.preventDefault()
        goto(total - 1)
        break
      default:
        // ignore other keys
        break
    }
  }

  onMounted(() => {
    if (typeof window !== 'undefined') {
      window.addEventListener('keydown', onKeydown)
    }
  })

  onBeforeUnmount(() => {
    if (typeof window !== 'undefined') {
      window.removeEventListener('keydown', onKeydown)
    }
  })

  return {
    index: index as Readonly<Ref<number>>,
    direction: direction as Readonly<Ref<HomeSlideDirection>>,
    total,
    canNext: canNext as Readonly<Ref<boolean>>,
    canPrev: canPrev as Readonly<Ref<boolean>>,
    isFirst: isFirst as Readonly<Ref<boolean>>,
    isLast: isLast as Readonly<Ref<boolean>>,
    next,
    prev,
    goto,
  }
}
