<script setup lang="ts">
/**
 * GUIDANCE_ANALYSIS_COLOCATION_PLAN Phase E — pitch-program segment view.
 *
 * Commanded pitch is recovered from the guidance trace quaternion
 * (`quat_cmd`, [w,x,y,z]) via the standard NED Euler extraction
 * θ = asin(clamp(2(w·y − x·z), −1, 1)); actual pitch comes from the
 * telemetry samples (sim truth). Both series are labelled (Rule #36).
 */
import { computed } from 'vue'
import { useI18n } from '@/i18n/useI18n'
import SegmentSparkline from './SegmentSparkline.vue'
import type { ResolvedSegment } from '@/composables/useGuidanceTimeline'

const { t } = useI18n()

const props = defineProps<{ segment: ResolvedSegment }>()

const RAD2DEG = 180 / Math.PI

function quatPitchDeg(q: readonly number[] | null | undefined): number {
  if (!q || q.length < 4) return Number.NaN
  const [w, x, y, z] = q
  return Math.asin(Math.max(-1, Math.min(1, 2 * (w * y - x * z)))) * RAD2DEG
}

const commanded = computed(() => {
  const pts: { t: number; v: number }[] = []
  for (const s of props.segment.traceSlice) {
    const g = s.guidance
    if (!g?.has_quat_cmd) continue
    const deg = quatPitchDeg(g.quat_cmd)
    if (Number.isFinite(deg)) pts.push({ t: s.t, v: deg })
  }
  return pts
})

const actual = computed(() =>
  props.segment.telemetrySlice
    .filter((s) => Number.isFinite(s.pitch))
    .map((s) => ({ t: s.t, v: s.pitch })),
)

/** Peak |commanded − actual| via nearest-sample matching. */
const peakTrackingError = computed(() => {
  const cmd = commanded.value
  const act = actual.value
  if (cmd.length === 0 || act.length === 0) return null
  let peak = 0
  let j = 0
  for (const c of cmd) {
    while (j < act.length - 1 && Math.abs(act[j + 1].t - c.t) <= Math.abs(act[j].t - c.t)) {
      j += 1
    }
    const err = Math.abs(c.v - act[j].v)
    if (err > peak) peak = err
  }
  return peak
})

function fmt(v: number | null, digits = 1, unit = ''): string {
  if (v === null || !Number.isFinite(v)) return '—'
  return `${v.toFixed(digits)}${unit}`
}
</script>

<template>
  <div class="space-y-3" data-testid="pitch-program-segment-view">
    <h4 class="text-xs font-semibold text-text-primary">
      {{ t('gncGuidanceAnalysis.pitchTitle') }}
    </h4>

    <div v-if="commanded.length >= 2 || actual.length >= 2">
      <p class="mb-0.5 text-[10px] uppercase tracking-wider text-text-secondary">
        {{ t('gncGuidanceAnalysis.pitchChartTitle') }}
      </p>
      <div class="relative">
        <SegmentSparkline
          v-if="actual.length >= 2"
          :points="actual"
          color="rgb(148,163,184)"
          :aria-label="t('gncGuidanceAnalysis.actualLegend')"
        />
        <SegmentSparkline
          v-if="commanded.length >= 2"
          :points="commanded"
          color="rgb(34,211,238)"
          :aria-label="t('gncGuidanceAnalysis.commandedLegend')"
          :class="actual.length >= 2 ? 'absolute inset-0' : ''"
        />
      </div>
      <div class="mt-1 flex items-center gap-3 text-[10px]">
        <span class="inline-flex items-center gap-1 text-cyan-200">
          <span class="inline-block h-0.5 w-4 bg-cyan-400" aria-hidden="true" />
          {{ t('gncGuidanceAnalysis.commandedLegend') }}
        </span>
        <span class="inline-flex items-center gap-1 text-text-secondary">
          <span class="inline-block h-0.5 w-4 bg-slate-400" aria-hidden="true" />
          {{ t('gncGuidanceAnalysis.actualLegend') }}
        </span>
      </div>
    </div>
    <p
      v-else
      class="text-[11px] text-text-secondary"
      data-testid="pitch-no-quat-cmd"
    >
      {{ t('gncGuidanceAnalysis.noQuatCmd') }}
    </p>

    <dl class="grid grid-cols-2 gap-x-3 gap-y-1.5 text-[11px]">
      <div>
        <dt class="text-text-secondary">{{ t('gncGuidanceAnalysis.peakTrackingError') }}</dt>
        <dd class="tabular-nums text-text-primary" data-testid="pitch-peak-error">
          {{ fmt(peakTrackingError, 1, '°') }}
        </dd>
      </div>
      <div>
        <dt class="text-text-secondary">{{ t('gncGuidanceAnalysis.duration') }}</dt>
        <dd class="tabular-nums text-text-primary">
          {{ fmt(segment.durationS, 1, ' s') }}
        </dd>
      </div>
    </dl>
  </div>
</template>
