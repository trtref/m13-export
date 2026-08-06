<script setup lang="ts">
/**
 * ThrustRing — radial telemetry indicator (Perceptual Plan §3.2).
 *
 * Driver: `thrust / thrustMax`. The ring stroke radius pulses as the
 * value moves; a dimmed background ring renders the budget so the
 * pilot can read "we are at 78% of certified thrust" at a glance,
 * without needing to read a number.
 *
 * SR-UX-010 compliance: there are no CSS animations. The ring's
 * geometry is derived directly from the prop on every render — when
 * telemetry stops, the ring stops moving.
 */
import { computed } from 'vue'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()

const props = defineProps<{
  thrust: number          // current thrust, N
  thrustMax: number       // certified maximum, N (denominator)
  size?: number           // box size in px, default 96
}>()

const size = computed(() => props.size ?? 96)
const stroke = computed(() => Math.max(4, size.value / 12))
const r = computed(() => (size.value - stroke.value * 2) / 2)
const cx = computed(() => size.value / 2)
const cy = computed(() => size.value / 2)
const circumference = computed(() => 2 * Math.PI * r.value)

const ratio = computed(() => {
  if (!Number.isFinite(props.thrust) || props.thrustMax <= 0) return 0
  return Math.max(0, Math.min(1.05, props.thrust / props.thrustMax))
})
const dash = computed(() => circumference.value * ratio.value)

const tone = computed(() => {
  if (ratio.value > 1.0) return 'stroke-danger'
  if (ratio.value > 0.92) return 'stroke-warning'
  if (ratio.value > 0.05) return 'stroke-accent'
  return 'stroke-text-muted'
})
</script>

<template>
  <div
    class="relative grid place-items-center"
    :style="{ width: `${size}px`, height: `${size}px` }"
    role="meter"
    :aria-valuenow="Math.round(ratio * 100)"
    aria-valuemin="0"
    aria-valuemax="100"
    :aria-label="t('thrustRing.aria', { n: Math.round(ratio * 100) })"
    data-sr="SR-UX-010"
  >
    <svg :width="size" :height="size" :viewBox="`0 0 ${size} ${size}`" class="-rotate-90">
      <!-- Track ring — represents the certified budget -->
      <circle
        :cx="cx" :cy="cy" :r="r"
        fill="none"
        class="stroke-line/60"
        :stroke-width="stroke"
      />
      <!-- Telemetry-driven arc -->
      <circle
        :cx="cx" :cy="cy" :r="r"
        fill="none"
        :stroke-width="stroke"
        stroke-linecap="round"
        :stroke-dasharray="`${dash} ${circumference}`"
        :class="tone"
      />
    </svg>
    <div class="absolute inset-0 grid place-items-center font-mono text-xs tabular-nums text-text-primary">
      <div class="text-center leading-none">
        <div class="text-[10px] text-text-muted">{{ t('thrustRing.thrust') }}</div>
        <div class="mt-0.5">{{ (ratio * 100).toFixed(0) }}%</div>
      </div>
    </div>
  </div>
</template>
