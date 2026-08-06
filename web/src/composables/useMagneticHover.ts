import { onBeforeUnmount, onMounted, ref, type Ref } from 'vue'

/**
 * Apple-style magnetic-button hover.
 * The element follows the cursor with eased translation while the pointer
 * is inside its bounding box, then springs back smoothly on leave.
 */
export function useMagneticHover(strength = 0.32) {
  const target: Ref<HTMLElement | null> = ref(null)

  function handleMove(e: MouseEvent) {
    const el = target.value
    if (!el) return
    const r = el.getBoundingClientRect()
    const x = e.clientX - (r.left + r.width / 2)
    const y = e.clientY - (r.top + r.height / 2)
    el.style.transform = `translate3d(${x * strength}px, ${y * strength}px, 0)`
  }
  function handleLeave() {
    const el = target.value
    if (!el) return
    el.style.transform = 'translate3d(0,0,0)'
  }

  onMounted(() => {
    const el = target.value
    if (!el) return
    el.style.transition = 'transform 420ms cubic-bezier(0.16, 1, 0.3, 1)'
    el.style.willChange = 'transform'
    el.addEventListener('mousemove', handleMove)
    el.addEventListener('mouseleave', handleLeave)
  })
  onBeforeUnmount(() => {
    const el = target.value
    if (!el) return
    el.removeEventListener('mousemove', handleMove)
    el.removeEventListener('mouseleave', handleLeave)
  })

  return { target }
}
