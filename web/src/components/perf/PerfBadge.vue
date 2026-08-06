<script setup lang="ts">
/**
 * PerfBadge — compact header pill that surfaces the perf budget state.
 *
 * Visible only when the store is `enabled` (so wizard pages with no
 * live rendering don't get a misleading "0 fps" badge). The colour
 * follows the worst of the three bands; clicking the badge expands a
 * tooltip with the per-metric numbers.
 */
import { computed, ref } from 'vue'
import { Activity, AlertTriangle, ChevronDown } from 'lucide-vue-next'
import { usePerfStore, PERF_BUDGETS } from '@/stores/usePerfStore'
import { t } from '@/i18n/useI18n'

const perf = usePerfStore()
const open = ref(false)

const tone = computed(() => {
  switch (perf.overallBand) {
    case 'breach': return 'border-danger/50 text-danger'
    case 'warn':   return 'border-warning/40 text-warning'
    case 'ok':     return 'border-success/40 text-success'
    default:       return 'border-line text-text-muted'
  }
})

function fmtMB(bytes: number | null): string {
  if (bytes === null) return '—'
  return `${(bytes / 1024 / 1024).toFixed(0)} MB`
}
function fmtFps(v: number | null): string {
  return v === null ? '—' : v.toFixed(0)
}
</script>

<template>
  <div v-if="perf.enabled" class="relative">
    <button
      class="inline-flex items-center gap-1.5 rounded-full border bg-graphite-deeper/40 px-2.5 py-1 text-2xs transition-colors hover:bg-graphite-deeper/70"
      :class="tone"
      :aria-expanded="open"
      :aria-label="t('perfBadge.aria', { band: perf.overallBand })"
      @click="open = !open"
    >
      <AlertTriangle v-if="perf.overallBand === 'breach'" :size="10" :stroke-width="1.6" />
      <Activity v-else :size="10" :stroke-width="1.6" />
      <span>{{ fmtFps(perf.fps) }} fps</span>
      <ChevronDown :size="10" :stroke-width="1.6" />
    </button>

    <Transition
      enter-active-class="transition-opacity duration-100"
      enter-from-class="opacity-0"
      enter-to-class="opacity-100"
      leave-active-class="transition-opacity duration-75"
      leave-from-class="opacity-100"
      leave-to-class="opacity-0"
    >
      <div
        v-if="open"
        class="absolute right-0 top-full z-30 mt-2 w-60 rounded-md border border-line bg-graphite-deeper/95 p-3 font-mono text-3xs shadow-xl backdrop-blur-md"
      >
        <div class="space-y-2">
          <div class="flex items-baseline justify-between">
            <span class="tracking-[0.18em] text-text-muted">fps</span>
            <span class="tabular-nums" :class="perf.fpsBand === 'breach' ? 'text-danger' : perf.fpsBand === 'warn' ? 'text-warning' : 'text-text-primary'">
              {{ fmtFps(perf.fps) }}
              <span class="ml-1 text-[10px] text-text-muted">≥ {{ PERF_BUDGETS.fpsOk }}</span>
            </span>
          </div>
          <div class="flex items-baseline justify-between">
            <span class="tracking-[0.18em] text-text-muted">heap</span>
            <span class="tabular-nums" :class="perf.heapBand === 'breach' ? 'text-danger' : perf.heapBand === 'warn' ? 'text-warning' : 'text-text-primary'">
              {{ fmtMB(perf.heapBytes) }}
              <span class="ml-1 text-[10px] text-text-muted">≤ {{ PERF_BUDGETS.heapOkMB }} MB</span>
            </span>
          </div>
          <div class="flex items-baseline justify-between">
            <span class="tracking-[0.18em] text-text-muted">webgl</span>
            <span class="tabular-nums" :class="perf.ctxBand === 'breach' ? 'text-danger' : perf.ctxBand === 'warn' ? 'text-warning' : 'text-text-primary'">
              {{ perf.webglContexts }}
              <span class="ml-1 text-[10px] text-text-muted">≤ {{ PERF_BUDGETS.ctxOk }}</span>
            </span>
          </div>
        </div>
        <div class="mt-3 border-t border-line pt-2 text-[10px] text-text-muted">
          {{ t('perfBadge.footer') }}
        </div>
      </div>
    </Transition>
  </div>
</template>
