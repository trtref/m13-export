/**
 * Global toast notifications. The container is mounted once at the App
 * level (`@/components/ToastContainer.vue`) and any module can `push()`
 * a toast without prop-drilling.
 *
 * Toasts auto-dismiss after `duration` ms (default 4s). `push()` returns
 * the id so callers can dismiss programmatically.
 *
 * J-R7.31.22 — Optional `action: { label, onClick }` lets callers attach
 * a single button to the toast body (e.g. "↺ Undo" after a destructive
 * mutation). Rule #34 sandbox philosophy: every reversible change must
 * carry an in-flow revert affordance — the action toast replaces the
 * blocking `window.confirm()` anti-pattern. The action prop is OPTIONAL
 * so every existing caller (~22 sites) keeps bit-exact behaviour.
 *
 * @req Rule #23 + Rule #34 — single generic action affordance
 */
import { defineStore } from 'pinia'
import { ref } from 'vue'

export type ToastKind = 'info' | 'success' | 'warning' | 'error'

/**
 * Optional single action button rendered inside the toast body
 * (between detail line and dismiss X). Clicking the button fires
 * `onClick()` THEN dismisses the toast — callers don't need to dismiss
 * manually. Label is rendered verbatim (no auto-translation), keep it
 * short (≤ ~12 chars). Example: `{ label: '↺ Undo', onClick: () => … }`.
 *
 * @req Rule #34 sandbox UX — in-flow revert (no modal dialogs)
 */
export interface ToastAction {
  label: string
  onClick: () => void
}

export interface Toast {
  id: number
  kind: ToastKind
  title: string
  detail?: string
  duration: number
  createdAt: number
  action?: ToastAction
}

let nextId = 1

export const useToastStore = defineStore('toast', () => {
  const toasts = ref<Toast[]>([])

  function push(input: {
    kind?: ToastKind
    title: string
    detail?: string
    duration?: number
    action?: ToastAction
  }): number {
    const id = nextId++
    const toast: Toast = {
      id,
      kind: input.kind ?? 'info',
      title: input.title,
      detail: input.detail,
      duration: input.duration ?? 4000,
      createdAt: Date.now(),
      action: input.action,
    }
    toasts.value.push(toast)
    if (toast.duration > 0) {
      setTimeout(() => dismiss(id), toast.duration)
    }
    return id
  }

  function dismiss(id: number) {
    const idx = toasts.value.findIndex((t) => t.id === id)
    if (idx >= 0) toasts.value.splice(idx, 1)
  }

  function clear() {
    toasts.value = []
  }

  // Convenience helpers — every page reaches for these.
  const info = (title: string, detail?: string) => push({ kind: 'info', title, detail })
  const success = (title: string, detail?: string) => push({ kind: 'success', title, detail })
  const warning = (title: string, detail?: string) => push({ kind: 'warning', title, detail, duration: 6000 })
  const error = (title: string, detail?: string) => push({ kind: 'error', title, detail, duration: 8000 })

  return { toasts, push, dismiss, clear, info, success, warning, error }
})
