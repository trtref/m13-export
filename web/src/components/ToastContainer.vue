<script setup lang="ts">
/**
 * Single mount of the global toast list. Place at the root of `App.vue`.
 * Lives at the top-right corner; stacks newest on top.
 *
 * J-R7.31.22 — Renders the optional `action` button (e.g. "↺ Undo")
 * inside the toast body when callers attach one via `toast.push({
 * action: { label, onClick } })`. Clicking the button fires the
 * caller's `onClick` THEN dismisses the toast — callers don't need to
 * dismiss manually. Closes the Rule #34 sandbox-UX gap where
 * `Page11MissionClass.vue::pick()` reached for the blocking
 * `window.confirm()` because the toast layer had no in-flow revert
 * affordance.
 */
import { CheckCircle2, AlertCircle, AlertTriangle, Info, X } from 'lucide-vue-next'
import { useToastStore, type Toast, type ToastKind } from '@/stores/useToastStore'
import { useI18n } from '@/i18n/useI18n'

// Aliased `tr` because `t` is the per-toast v-for variable below.
const { t: tr } = useI18n()

const toasts = useToastStore()

function fireAction(t: Toast): void {
  // Rule #13 fail-loud — if the caller's handler throws, surface it
  // synchronously and STILL dismiss the toast (the action is already
  // taken from the operator's perspective). Re-throwing would leave
  // the toast on-screen with no way to recover.
  try {
    t.action?.onClick()
  } catch (e) {
    // eslint-disable-next-line no-console
    console.error('[ToastContainer] action handler threw', e)
  } finally {
    toasts.dismiss(t.id)
  }
}

const kindIcon = {
  info: Info,
  success: CheckCircle2,
  warning: AlertTriangle,
  error: AlertCircle,
}
const kindColor: Record<ToastKind, string> = {
  info: 'border-line text-text-secondary',
  success: 'border-success/30 text-success',
  warning: 'border-warning/30 text-warning',
  error: 'border-danger/30 text-danger',
}
const kindBg: Record<ToastKind, string> = {
  info: 'bg-graphite/95',
  success: 'bg-success/[0.06]',
  warning: 'bg-warning/[0.06]',
  error: 'bg-danger/[0.06]',
}
</script>

<template>
  <Teleport to="body">
    <div
      class="pointer-events-none fixed right-4 top-4 z-[1000] flex w-full max-w-sm flex-col gap-2"
      role="region"
      :aria-label="tr('toastContainer.aria')"
    >
      <TransitionGroup
        enter-active-class="transition-all duration-300 ease-aerospace"
        enter-from-class="-translate-y-2 opacity-0"
        leave-active-class="transition-all duration-200 ease-aerospace"
        leave-to-class="translate-x-4 opacity-0"
      >
        <div
          v-for="t in toasts.toasts"
          :key="t.id"
          class="pointer-events-auto rounded-lg border px-4 py-3 shadow-[0_8px_28px_rgba(0,0,0,0.35)] backdrop-blur-xl"
          :class="[kindColor[t.kind], kindBg[t.kind]]"
          role="status"
          aria-live="polite"
        >
          <div class="flex items-start gap-3">
            <component
              :is="kindIcon[t.kind]"
              :size="14"
              :stroke-width="1.6"
              class="mt-0.5 shrink-0"
            />
            <div class="flex-1 space-y-0.5">
              <div class="font-display text-sm font-medium tracking-tight text-text-primary">
                {{ t.title }}
              </div>
              <div v-if="t.detail" class="text-2xs leading-relaxed text-text-secondary">
                {{ t.detail }}
              </div>
              <!--
                J-R7.31.22 — Optional action button. Rendered inside the
                body so the dismiss `X` in the corner stays scoped to
                "just close, take no action". Inherits the toast's kind
                colour palette so an Undo on a warning toast (amber) and
                an Undo on an error toast (red) both stay coherent with
                the surrounding chrome. Tailwind `currentColor` ties the
                border + text to the outer `kindColor[t.kind]` class on
                the toast root.
              -->
              <button
                v-if="t.action"
                type="button"
                class="mt-1.5 inline-flex items-center gap-1 rounded-md border border-current/40 bg-current/[0.08] px-2 py-1 text-2xs font-medium transition-colors hover:bg-current/[0.16] focus:outline-none focus-visible:ring-1 focus-visible:ring-current/60"
                :data-testid="`toast-action-${t.id}`"
                @click.stop="fireAction(t)"
              >
                {{ t.action.label }}
              </button>
            </div>
            <button
              class="shrink-0 text-text-muted transition-colors hover:text-text-primary"
              :aria-label="tr('toastContainer.dismiss', { title: t.title })"
              @click="toasts.dismiss(t.id)"
            >
              <X :size="13" :stroke-width="1.6" />
            </button>
          </div>
        </div>
      </TransitionGroup>
    </div>
  </Teleport>
</template>
