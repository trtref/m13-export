import { onBeforeUnmount, ref, watch } from 'vue'

/**
 * Counts a number up from 0 to `target` over `duration` ms with eased curve.
 * Triggers automatically on `start = true` and re-runs when the target changes.
 */
export function useCountUp(targetValue: () => number, opts: { duration?: number; start?: () => boolean } = {}) {
  const { duration = 900, start = () => true } = opts
  const value = ref(0)
  let raf = 0
  let t0 = 0
  let from = 0
  let to = 0

  const ease = (t: number) => 1 - Math.pow(1 - t, 3)

  function tick(now: number) {
    const elapsed = now - t0
    const t = Math.min(1, elapsed / duration)
    value.value = from + (to - from) * ease(t)
    if (t < 1) raf = requestAnimationFrame(tick)
  }

  function go(next: number) {
    cancelAnimationFrame(raf)
    from = value.value
    to = next
    t0 = performance.now()
    raf = requestAnimationFrame(tick)
  }

  watch(
    [targetValue, start],
    ([nextTarget, ok]) => {
      if (!ok) return
      go(nextTarget)
    },
    { immediate: true },
  )

  onBeforeUnmount(() => cancelAnimationFrame(raf))

  return { value }
}
