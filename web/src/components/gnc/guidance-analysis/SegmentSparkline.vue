<script setup lang="ts">
/**
 * GUIDANCE_ANALYSIS_COLOCATION_PLAN — shared SVG sparkline for
 * per-segment time series (Rule #23). Pure presentational: takes
 * `{ t, v }` points already sliced to the segment window and draws a
 * polyline with an optional zero/reference line.
 */
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    points: { t: number; v: number }[]
    /** Optional horizontal reference value drawn as a dashed line. */
    reference?: number | null
    height?: number
    color?: string
    ariaLabel?: string
  }>(),
  {
    reference: null,
    height: 96,
    color: 'rgb(34,211,238)',
    ariaLabel: '',
  },
)

const W = 320
const PAD = 8

const finite = computed(() =>
  props.points.filter((p) => Number.isFinite(p.t) && Number.isFinite(p.v)),
)

const bounds = computed(() => {
  const pts = finite.value
  if (pts.length === 0) return null
  let tMin = Infinity
  let tMax = -Infinity
  let vMin = Infinity
  let vMax = -Infinity
  for (const p of pts) {
    if (p.t < tMin) tMin = p.t
    if (p.t > tMax) tMax = p.t
    if (p.v < vMin) vMin = p.v
    if (p.v > vMax) vMax = p.v
  }
  if (props.reference !== null && Number.isFinite(props.reference)) {
    if (props.reference < vMin) vMin = props.reference
    if (props.reference > vMax) vMax = props.reference
  }
  if (tMax - tMin < 1e-9) tMax = tMin + 1
  if (vMax - vMin < 1e-9) {
    vMax += 1
    vMin -= 1
  }
  return { tMin, tMax, vMin, vMax }
})

function xOf(t: number): number {
  const b = bounds.value!
  return PAD + ((W - 2 * PAD) * (t - b.tMin)) / (b.tMax - b.tMin)
}

function yOf(v: number): number {
  const b = bounds.value!
  return (
    props.height - PAD - ((props.height - 2 * PAD) * (v - b.vMin)) / (b.vMax - b.vMin)
  )
}

const pathD = computed(() => {
  if (!bounds.value || finite.value.length < 2) return ''
  const pts = finite.value
  return (
    `M ${xOf(pts[0].t).toFixed(2)},${yOf(pts[0].v).toFixed(2)} ` +
    pts
      .slice(1)
      .map((p) => `L ${xOf(p.t).toFixed(2)},${yOf(p.v).toFixed(2)}`)
      .join(' ')
  )
})

const refY = computed(() => {
  if (!bounds.value) return null
  if (props.reference === null || !Number.isFinite(props.reference)) return null
  return yOf(props.reference)
})
</script>

<template>
  <svg
    :viewBox="`0 0 ${W} ${height}`"
    :height="height"
    class="w-full"
    role="img"
    :aria-label="ariaLabel"
    data-testid="segment-sparkline"
  >
    <line
      v-if="refY !== null"
      :x1="PAD"
      :x2="W - PAD"
      :y1="refY"
      :y2="refY"
      stroke="rgb(148,163,184)"
      stroke-width="1"
      stroke-dasharray="4 3"
    />
    <path v-if="pathD" :d="pathD" fill="none" :stroke="color" stroke-width="1.5" />
  </svg>
</template>
