<script setup lang="ts">
/**
 * FinGauges — four needles for the fin deflections (Perceptual Plan §3.2).
 *
 * Driver: `fins[4]` (degrees, signed). Range ±15° is the typical
 * actuator throw on this airframe; we render needles inside that
 * envelope and clamp visually beyond it. The plan calls for the
 * spring stiffness to scale with `q/qMax` — the cue the operator
 * needs is "the fins are working harder under high-Q". We capture
 * that visually by widening the needle (heavier stroke) as the
 * supplied `qRatio` rises.
 *
 * SR-UX-010: needle angle = pure function of `fins[i]`. No timer.
 */
import { computed } from 'vue'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()

const props = defineProps<{
  fins: [number, number, number, number]   // deg, +/-
  qRatio?: number                            // q / qMax in [0..1+]
}>()

const labels = ['F₁', 'F₂', 'F₃', 'F₄']

const stroke = computed(() => {
  const q = Math.max(0, Math.min(1.2, props.qRatio ?? 0))
  // 1px → 2.4px as q-ratio crosses 0 → 1.2
  return 1.0 + q * 1.4
})

function needleAngle(deg: number): number {
  // Map ±15° to needle ±60° (so the dial is comfortably readable).
  const clamped = Math.max(-15, Math.min(15, deg || 0))
  return (clamped / 15) * 60
}

function tone(deg: number): string {
  const ad = Math.abs(deg || 0)
  if (ad > 12) return 'stroke-danger'
  if (ad > 8) return 'stroke-warning'
  return 'stroke-accent'
}

const needles = computed(() => props.fins.map((d, i) => ({
  label: labels[i],
  deg: d ?? 0,
  angle: needleAngle(d ?? 0),
  tone: tone(d ?? 0),
})))
</script>

<template>
  <div
    class="grid grid-cols-4 gap-2 rounded-md border border-line bg-graphite-deeper/40 p-2"
    role="group"
    :aria-label="t('finGauges.aria')"
    data-sr="SR-UX-010"
  >
    <div v-for="n in needles" :key="n.label" class="flex flex-col items-center">
      <svg viewBox="-50 -50 100 100" class="h-12 w-12">
        <!-- Tick marks at ±60° (matches the ±15° range) -->
        <line x1="-44" y1="0" x2="-36" y2="0" class="stroke-line" stroke-width="1" />
        <line x1="36" y1="0" x2="44" y2="0" class="stroke-line" stroke-width="1" />
        <!-- Centre pivot -->
        <circle cx="0" cy="0" r="2" class="fill-text-muted" />
        <!-- Needle -->
        <line
          x1="0" y1="0" x2="38" y2="0"
          :class="n.tone"
          :stroke-width="stroke"
          stroke-linecap="round"
          :transform="`rotate(${n.angle})`"
        />
      </svg>
      <div class="font-mono text-[9px] tracking-widest text-text-muted">{{ n.label }}</div>
      <div class="font-mono text-[10px] tabular-nums text-text-primary">{{ n.deg.toFixed(1) }}°</div>
    </div>
  </div>
</template>
