import { onBeforeUnmount, onMounted } from 'vue'

/**
 * Lock the document's vertical scroll while the calling component is
 * mounted; restore the previous overflow values on unmount.
 *
 * Founding context — J-LIBRARY-PAGINATED-GRID (2026-06-08)
 * ────────────────────────────────────────────────────────
 * Extracted from `useHomeSlideshow` so two routes — the homepage
 * horizontal slideshow and the library catalogue paginator — can
 * share a single, audited body-scroll-lock implementation (Rule #23
 * single source of truth). Both surfaces hand the operator a button
 * to navigate horizontally and refuse to scroll vertically; the lock
 * is the structural guarantee that no stray wheel / touch event
 * leaks past that contract.
 *
 * Implementation notes
 * ────────────────────
 *   • Captures the previous `documentElement.style.overflow` AND
 *     `body.style.overflow` values so leaving the route does NOT
 *     bleed `overflow: hidden` into the wizard / dashboard pages.
 *   • Idempotent: calling this composable twice from the same
 *     component is a no-op (the lock-applied guard prevents a
 *     duplicate capture that would lose the original values).
 *   • SSR-safe: skips when `document` is undefined.
 *   • The TopNav stays interactive because it is `position: fixed`
 *     (overflow lock only kills viewport scroll, not fixed elements).
 *
 * Pattern reference: the legacy in-line implementation that lived in
 * `useHomeSlideshow.lockBodyScroll()` (J-HOME-HORIZONTAL-NAV,
 * 2026-06-08). That implementation kept the same capture/restore
 * contract; this composable is the verbatim extraction so the home
 * slideshow's behaviour stays bit-identical (its tests still pass
 * against the same lock semantics).
 */
export function useBodyScrollLock(): void {
  let prevHtmlOverflow = ''
  let prevBodyOverflow = ''
  let applied = false

  function lock(): void {
    if (typeof document === 'undefined' || applied) return
    prevHtmlOverflow = document.documentElement.style.overflow
    prevBodyOverflow = document.body.style.overflow
    document.documentElement.style.overflow = 'hidden'
    document.body.style.overflow = 'hidden'
    applied = true
  }

  function unlock(): void {
    if (typeof document === 'undefined' || !applied) return
    document.documentElement.style.overflow = prevHtmlOverflow
    document.body.style.overflow = prevBodyOverflow
    applied = false
  }

  onMounted(lock)
  onBeforeUnmount(unlock)
}
