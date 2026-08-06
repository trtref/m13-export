import { onBeforeUnmount, onMounted, ref, type Ref } from 'vue'

export interface ScrollRevealOptions {
  /** 0..1 — how much of the element must be visible before reveal triggers. */
  threshold?: number
  /** CSS root margin */
  rootMargin?: string
  /** Delay (ms) before applying revealed state — useful for stagger. */
  delay?: number
  /** Reveal once and stop observing. */
  once?: boolean
}

/**
 * Apple-style fade/slide reveal driven by IntersectionObserver.
 * Use the returned `target` ref on any element; consume `revealed` for animation classes.
 */
export function useScrollReveal(opts: ScrollRevealOptions = {}) {
  const { threshold = 0.18, rootMargin = '0px 0px -8% 0px', delay = 0, once = true } = opts
  const target: Ref<HTMLElement | null> = ref(null)
  const revealed = ref(false)
  let observer: IntersectionObserver | null = null
  let timer: ReturnType<typeof setTimeout> | null = null

  onMounted(() => {
    if (!target.value) return
    if (typeof IntersectionObserver === 'undefined') {
      revealed.value = true
      return
    }
    observer = new IntersectionObserver(
      (entries) => {
        for (const e of entries) {
          if (e.isIntersecting) {
            if (delay > 0) {
              timer = setTimeout(() => (revealed.value = true), delay)
            } else {
              revealed.value = true
            }
            if (once) observer?.disconnect()
          } else if (!once) {
            revealed.value = false
          }
        }
      },
      { threshold, rootMargin },
    )
    observer.observe(target.value)
  })

  onBeforeUnmount(() => {
    observer?.disconnect()
    if (timer) clearTimeout(timer)
  })

  return { target, revealed }
}
