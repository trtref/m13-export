<script setup lang="ts">
/**
 * MachIndicator — colour-banded Mach number (Perceptual Plan §3.2).
 *
 * Driver: `mach`. Bands: `cyan < 0.8`, `amber 0.8-1.2`, `red > 1.2`.
 * The number scales up momentarily as it crosses Mach 1 — that's the
 * only "animation" the component carries, and it is a function of the
 * value itself, not a setInterval.
 *
 * SR-UX-010: number scale is derived from `mach`, no detached
 * CSS keyframes.
 */
import { computed } from 'vue'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()

const props = defineProps<{ mach: number }>()

const band = computed(() => {
  if (!Number.isFinite(props.mach)) return 'na'
  if (props.mach > 1.2) return 'sup'
  if (props.mach >= 0.8) return 'trans'
  return 'sub'
})

const tone = computed(() => {
  switch (band.value) {
    case 'sup':   return 'text-danger'
    case 'trans': return 'text-warning'
    case 'sub':   return 'text-accent'
    default:      return 'text-text-muted'
  }
})

// Subtle scale-up across the transonic band so the eye notices the
// crossing. Range: 1.0 → 1.06 over 0.8 ≤ M ≤ 1.0.
const scale = computed(() => {
  const m = Math.max(0, Math.min(1.5, props.mach || 0))
  if (m >= 0.8 && m < 1.0) return 1.0 + (m - 0.8) * 0.30
  if (m >= 1.0 && m < 1.2) return 1.06 - (m - 1.0) * 0.30
  return 1.0
})

const label = computed(() => {
  switch (band.value) {
    case 'sup':   return t('machIndicator.supersonic')
    case 'trans': return t('machIndicator.transonic')
    case 'sub':   return t('machIndicator.subsonic')
    default:      return '—'
  }
})
</script>

<template>
  <div
    class="rounded-md border border-line bg-graphite-deeper/40 px-3 py-2 font-mono"
    role="meter"
    :aria-valuenow="Number.isFinite(props.mach) ? props.mach.toFixed(2) : 0"
    aria-valuemin="0"
    aria-valuemax="3"
    :aria-label="t('machIndicator.aria')"
    data-sr="SR-UX-010"
  >
    <div class="text-[10px] text-text-muted">mach</div>
    <div
      class="mt-0.5 inline-block origin-left tabular-nums leading-none"
      :class="tone"
      :style="{ transform: `scale(${scale})`, fontSize: '1.5rem' }"
    >
      {{ Number.isFinite(props.mach) ? props.mach.toFixed(2) : '—' }}
    </div>
    <div class="mt-1 text-[10px] text-text-muted">{{ label }}</div>
  </div>
</template>
