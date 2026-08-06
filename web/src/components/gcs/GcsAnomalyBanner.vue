<script setup lang="ts">
/**
 * GcsAnomalyBanner — sticky-top warning surface for active anomalies.
 *
 * Shows the latest anomaly raised over the WS stream, colour-coded by
 * level (warning = amber, critical = red). The operator can dismiss it
 * — once dismissed it won't reappear unless a NEW anomaly arrives
 * (because the store keys anomalies by a monotonic counter, not just
 * by content).
 *
 * Auto-dismiss is intentionally NOT applied: a critical anomaly stays
 * visible until the operator acknowledges it.
 */
import { computed } from 'vue'
import { AlertTriangle, ShieldAlert, X } from 'lucide-vue-next'
import { useFlightStore } from '@/stores/useFlightStore'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()

const flight = useFlightStore()

const anomaly = computed(() => flight.currentAnomaly)
const isCritical = computed(() => anomaly.value?.level === 'critical')

function fmtElapsed(ts: number): string {
  const sec = Math.max(0, Math.floor((Date.now() - ts) / 1000))
  if (sec < 60) return t('gcsAnomaly.secAgo', { s: sec })
  const m = Math.floor(sec / 60)
  return t('gcsAnomaly.minAgo', { m, s: sec % 60 })
}

function dismiss() {
  if (anomaly.value) flight.dismissAnomaly(anomaly.value.id)
}
</script>

<template>
  <Transition
    enter-active-class="transition-all duration-200 ease-out"
    enter-from-class="-translate-y-full opacity-0"
    enter-to-class="translate-y-0 opacity-100"
    leave-active-class="transition-all duration-150 ease-in"
    leave-from-class="translate-y-0 opacity-100"
    leave-to-class="-translate-y-full opacity-0"
  >
    <div
      v-if="anomaly"
      class="sticky top-0 z-30 flex items-center gap-3 border-b px-6 py-3"
      :class="isCritical
        ? 'border-danger/40 bg-danger/[0.10] text-danger'
        : 'border-warning/40 bg-warning/[0.10] text-warning'"
      role="alert"
      :aria-live="isCritical ? 'assertive' : 'polite'"
    >
      <component
        :is="isCritical ? ShieldAlert : AlertTriangle"
        :size="16"
        :stroke-width="1.6"
        :class="isCritical ? 'animate-pulse' : ''"
      />
      <div class="flex-1 min-w-0">
        <div class="flex items-center gap-3">
          <span class="text-2xs">
            {{ isCritical ? t('gcsAnomaly.criticalAnomaly') : t('gcsAnomaly.anomaly') }}
          </span>
          <span class="text-2xs opacity-70">
            {{ fmtElapsed(anomaly.ts) }}
          </span>
        </div>
        <div class="mt-0.5 truncate font-display text-sm">{{ anomaly.detail }}</div>
      </div>
      <button
        class="shrink-0 rounded-full border border-current/30 bg-graphite-deeper/40 px-3 py-1 text-2xs transition-colors hover:bg-graphite-deeper/70"
        :aria-label="t('gcsAnomaly.dismissAria')"
        @click="dismiss"
      >
        <X :size="11" :stroke-width="1.6" class="inline" />
        <span class="ml-1">{{ t('gcsAnomaly.acknowledge') }}</span>
      </button>
    </div>
  </Transition>
</template>
