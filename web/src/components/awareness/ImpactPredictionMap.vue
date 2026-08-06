<!--
  R5.14 — ImpactPredictionMap UI.

  Lightweight 2-D top-down projection (NED north on the y-axis, east on
  the x-axis) showing:

    ▲ launch site (origin)
    ✕ predicted impact point
    ◯ optional target (if `target` prop is set)
    ━ trajectory line from launch to impact (straight-line approximation
      since the integrator gives endpoint-only data on this endpoint)

  Pure SVG — no Three.js / no Canvas2D — so the cockpit's first-paint
  budget is preserved. Map auto-centers + auto-scales the impact point
  + target into the viewport.

  @req SR-IMP-001 SR-IMP-002 SR-AWARE-002
-->
<script setup lang="ts">
import { computed } from 'vue'

import type { ImpactPrediction, Vector3 } from '../../api/awareness'
import { t } from '@/i18n/useI18n'

interface Props {
  impact: ImpactPrediction | null
  /** Optional target NED position (origin-relative). */
  target?: Vector3 | null
  /** Map dimensions in pixels. */
  width?: number
  height?: number
}

const props = withDefaults(defineProps<Props>(), {
  target: null,
  width: 360,
  height: 240,
})

interface ProjectedPoint {
  /** Pixel-space x (right = east). */
  cx: number
  /** Pixel-space y (down = south). */
  cy: number
  /** Original world-space metres for tooltip rendering. */
  east_m: number
  north_m: number
}

const PADDING_PX = 24

const points = computed(() => {
  // World-space (NED): pos.x = north, pos.y = east.
  const pts: { east: number; north: number; label: string }[] = [
    { east: 0, north: 0, label: 'launch' },
  ]
  if (props.impact) {
    pts.push({
      east: props.impact.predicted_impact_pos_ned_m.y,
      north: props.impact.predicted_impact_pos_ned_m.x,
      label: 'impact',
    })
  }
  if (props.target) {
    pts.push({
      east: props.target.y,
      north: props.target.x,
      label: 'target',
    })
  }
  return pts
})

const bbox = computed(() => {
  let minE = -50, maxE = 50, minN = -50, maxN = 50
  for (const p of points.value) {
    if (p.east < minE) minE = p.east
    if (p.east > maxE) maxE = p.east
    if (p.north < minN) minN = p.north
    if (p.north > maxN) maxN = p.north
  }
  // Pad by 5 % in each direction for breathing room.
  const padE = Math.max(50, (maxE - minE) * 0.05)
  const padN = Math.max(50, (maxN - minN) * 0.05)
  return {
    minE: minE - padE,
    maxE: maxE + padE,
    minN: minN - padN,
    maxN: maxN + padN,
  }
})

function project(east: number, north: number): ProjectedPoint {
  const { minE, maxE, minN, maxN } = bbox.value
  const w = props.width - 2 * PADDING_PX
  const h = props.height - 2 * PADDING_PX
  const fx = (east - minE) / (maxE - minE || 1)
  const fy = 1 - (north - minN) / (maxN - minN || 1)  // flip so north is up
  return {
    cx: PADDING_PX + fx * w,
    cy: PADDING_PX + fy * h,
    east_m: east,
    north_m: north,
  }
}

const launchPx = computed(() => project(0, 0))
const impactPx = computed(() => {
  if (!props.impact) return null
  return project(
    props.impact.predicted_impact_pos_ned_m.y,
    props.impact.predicted_impact_pos_ned_m.x,
  )
})
const targetPx = computed(() => {
  if (!props.target) return null
  return project(props.target.y, props.target.x)
})

const trajectoryD = computed(() => {
  if (!impactPx.value) return ''
  return `M${launchPx.value.cx},${launchPx.value.cy} L${impactPx.value.cx},${impactPx.value.cy}`
})

function fmt(meters: number): string {
  if (Math.abs(meters) >= 1000) return `${(meters / 1000).toFixed(2)} km`
  return `${meters.toFixed(0)} m`
}
</script>

<template>
  <section
    class="impact-map rounded-lg border border-zinc-200 bg-white p-4 shadow-sm dark:border-zinc-700 dark:bg-zinc-900"
    :aria-label="t('impactMap.aria')"
  >
    <header class="mb-3 flex items-center justify-between">
      <h2 class="text-lg font-semibold">{{ t('impactMap.title') }}</h2>
      <span
        v-if="props.impact?.converged === false"
        class="rounded bg-amber-100 px-2 py-0.5 text-xs text-amber-800"
        :title="t('impactMap.truncatedTitle')"
      >
        {{ t('impactMap.truncated') }}
      </span>
    </header>

    <!-- Zarchan Ch.4: low MC sample count ⇒ unreliable ellipse (non-blocking). -->
    <p
      v-if="props.impact?.sampling_advisory"
      class="mb-3 rounded border border-amber-300 bg-amber-50 px-2 py-1 text-xs text-amber-800 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-200"
      role="status"
      data-testid="impact-sampling-advisory"
    >
      {{ props.impact.sampling_advisory }}
    </p>

    <p
      v-if="!props.impact"
      class="py-8 text-center text-xs text-zinc-400"
    >
      {{ t('impactMap.polling') }}
    </p>

    <template v-else>
      <svg
        :width="props.width"
        :height="props.height"
        :viewBox="`0 0 ${props.width} ${props.height}`"
        class="mx-auto block rounded border border-zinc-200 bg-zinc-50 dark:border-zinc-700 dark:bg-zinc-800"
        role="img"
        :aria-label="t('impactMap.mapAria')"
      >
        <!-- compass rose -->
        <text
          :x="props.width / 2"
          y="14"
          text-anchor="middle"
          class="fill-zinc-400 text-[10px]"
        >N</text>
        <text
          :x="props.width / 2"
          :y="props.height - 6"
          text-anchor="middle"
          class="fill-zinc-400 text-[10px]"
        >S</text>
        <text
          :x="6"
          :y="props.height / 2"
          dominant-baseline="middle"
          class="fill-zinc-400 text-[10px]"
        >W</text>
        <text
          :x="props.width - 6"
          :y="props.height / 2"
          text-anchor="end"
          dominant-baseline="middle"
          class="fill-zinc-400 text-[10px]"
        >E</text>

        <!-- trajectory line -->
        <path
          :d="trajectoryD"
          stroke="#0ea5e9"
          stroke-width="1.5"
          fill="none"
          stroke-dasharray="4 3"
        />

        <!-- launch site -->
        <polygon
          :points="`${launchPx.cx - 6},${launchPx.cy + 6} ${launchPx.cx + 6},${launchPx.cy + 6} ${launchPx.cx},${launchPx.cy - 6}`"
          fill="#10b981"
          stroke="#065f46"
          stroke-width="1"
        />
        <text
          :x="launchPx.cx + 9"
          :y="launchPx.cy + 4"
          class="fill-zinc-700 text-[10px] dark:fill-zinc-200"
        >{{ t('impactMap.launch') }}</text>

        <!-- target (optional) -->
        <template v-if="targetPx">
          <circle
            :cx="targetPx.cx"
            :cy="targetPx.cy"
            r="6"
            fill="none"
            stroke="#0ea5e9"
            stroke-width="2"
          />
          <text
            :x="targetPx.cx + 9"
            :y="targetPx.cy + 4"
            class="fill-zinc-700 text-[10px] dark:fill-zinc-200"
          >{{ t('impactMap.target') }}</text>
        </template>

        <!-- impact -->
        <g v-if="impactPx">
          <line
            :x1="impactPx.cx - 6"
            :y1="impactPx.cy - 6"
            :x2="impactPx.cx + 6"
            :y2="impactPx.cy + 6"
            stroke="#dc2626"
            stroke-width="2"
          />
          <line
            :x1="impactPx.cx - 6"
            :y1="impactPx.cy + 6"
            :x2="impactPx.cx + 6"
            :y2="impactPx.cy - 6"
            stroke="#dc2626"
            stroke-width="2"
          />
          <text
            :x="impactPx.cx + 9"
            :y="impactPx.cy + 4"
            class="fill-red-700 text-[10px]"
          >{{ t('impactMap.impact') }}</text>
        </g>
      </svg>

      <dl class="mt-3 grid grid-cols-2 gap-x-3 gap-y-1 text-xs">
        <dt class="text-zinc-500">{{ t('impactMap.eta') }}</dt>
        <dd class="font-mono">
          {{ props.impact.time_to_impact_s.toFixed(1) }} s
        </dd>
        <dt class="text-zinc-500">{{ t('impactMap.range') }}</dt>
        <dd class="font-mono">{{ fmt(props.impact.horizontal_range_m) }}</dd>
        <template v-if="props.impact.miss_distance_m !== null">
          <dt class="text-zinc-500">{{ t('impactMap.miss') }}</dt>
          <dd class="font-mono">
            {{ fmt(props.impact.miss_distance_m) }}
          </dd>
        </template>
        <dt class="text-zinc-500">{{ t('impactMap.steps') }}</dt>
        <dd class="font-mono">{{ props.impact.integration_steps }}</dd>
      </dl>
    </template>
  </section>
</template>
