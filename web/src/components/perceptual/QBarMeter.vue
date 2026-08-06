<script setup lang="ts">
/**
 * QBarMeter — horizontal dynamic-pressure budget (Perceptual Plan §3.2).
 *
 * Driver: `q / qMax`. Tick at 0.7 (warn) and 0.9 (critical). The
 * fill width is bound directly to the ratio, so when telemetry pauses
 * the bar freezes — exactly the cue we want for a stale link.
 *
 * SR-UX-010: width is a value derivative; no CSS keyframes.
 */
import { computed } from 'vue'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()

const props = defineProps<{
  q: number       // current dynamic pressure, Pa
  qMax: number    // budget, Pa
}>()

const ratio = computed(() => {
  if (!Number.isFinite(props.q) || props.qMax <= 0) return 0
  return Math.max(0, Math.min(1.10, props.q / props.qMax))
})

const tone = computed(() => {
  if (ratio.value > 0.9) return 'bg-danger'
  if (ratio.value > 0.7) return 'bg-warning'
  return 'bg-accent'
})
</script>

<template>
  <div
    class="rounded-md border border-line bg-graphite-deeper/40 px-3 py-2"
    role="meter"
    :aria-valuenow="Math.round(ratio * 100)"
    aria-valuemin="0"
    aria-valuemax="100"
    :aria-label="t('qBarMeter.aria')"
    data-sr="SR-UX-010"
  >
    <div class="flex items-baseline justify-between font-mono">
      <span class="text-[10px] text-text-muted">q-bar</span>
      <span class="tabular-nums text-2xs text-text-primary">{{ (ratio * 100).toFixed(0) }}%</span>
    </div>
    <div class="relative mt-1.5 h-2 overflow-hidden rounded-full bg-line/60">
      <div class="h-full transition-[width] duration-150 ease-out" :class="tone" :style="{ width: `${Math.min(100, ratio * 100)}%` }" />
      <!-- Warn + critical ticks -->
      <div class="absolute inset-y-0 left-[70%] w-px bg-warning/80" aria-hidden />
      <div class="absolute inset-y-0 left-[90%] w-px bg-danger/80" aria-hidden />
    </div>
  </div>
</template>
