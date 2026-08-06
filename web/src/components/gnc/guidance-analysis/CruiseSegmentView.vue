<script setup lang="ts">
/**
 * GUIDANCE_ANALYSIS_COLOCATION_PLAN Phase E — cruise / glide segment view.
 *
 * Altitude-hold quality vs the draft cruise altitude (disclosed source,
 * Rule #36), speed profile, and horizontal range consumed. When the run
 * carries no horizontal track (`north_m`/`east_m` absent) the range KPI
 * hides honestly instead of fabricating zeros.
 */
import { computed } from 'vue'
import { useI18n } from '@/i18n/useI18n'
import SegmentSparkline from './SegmentSparkline.vue'
import type { ResolvedSegment } from '@/composables/useGuidanceTimeline'

const { t } = useI18n()

const props = defineProps<{
  segment: ResolvedSegment
  /** True for `glide` (title changes); false for `cruise`. */
  glide?: boolean
  /** Draft cruise altitude (m); null/undefined → no reference line. */
  cruiseAltitudeM?: number | null
}>()

const altSeries = computed(() =>
  props.segment.telemetrySlice
    .filter((s) => Number.isFinite(s.alt))
    .map((s) => ({ t: s.t, v: s.alt })),
)

const speedStats = computed(() => {
  const speeds = props.segment.telemetrySlice
    .map((s) => s.speed)
    .filter((v) => Number.isFinite(v))
  if (speeds.length === 0) return null
  const min = Math.min(...speeds)
  const max = Math.max(...speeds)
  const mean = speeds.reduce((a, b) => a + b, 0) / speeds.length
  return { min, mean, max }
})

const horizontalRangeM = computed(() => {
  const pts = props.segment.telemetrySlice.filter(
    (s) =>
      typeof s.north_m === 'number' &&
      typeof s.east_m === 'number' &&
      Number.isFinite(s.north_m) &&
      Number.isFinite(s.east_m),
  )
  if (pts.length < 2) return null
  const a = pts[0]
  const b = pts[pts.length - 1]
  return Math.hypot((b.north_m as number) - (a.north_m as number), (b.east_m as number) - (a.east_m as number))
})

function fmt(v: number | null | undefined, digits = 1, unit = ''): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  return `${v.toFixed(digits)}${unit}`
}
</script>

<template>
  <div class="space-y-3" data-testid="cruise-segment-view">
    <h4 class="text-xs font-semibold text-text-primary">
      {{ glide ? t('gncGuidanceAnalysis.glideTitle') : t('gncGuidanceAnalysis.cruiseTitle') }}
    </h4>

    <div v-if="altSeries.length >= 2">
      <p class="mb-0.5 text-[10px] uppercase tracking-wider text-text-secondary">
        {{ t('gncGuidanceAnalysis.altitudeChart') }}
        <span v-if="cruiseAltitudeM != null" class="ml-1 normal-case tabular-nums">
          ({{ t('gncGuidanceAnalysis.targetAltitude') }}: {{ fmt(cruiseAltitudeM, 0, ' m') }}
          {{ t('gncGuidanceAnalysis.targetSourceDraft') }})
        </span>
      </p>
      <SegmentSparkline
        :points="altSeries"
        :reference="cruiseAltitudeM ?? null"
        :aria-label="t('gncGuidanceAnalysis.altitudeChart')"
      />
    </div>
    <p v-else class="text-[11px] text-text-secondary">
      {{ t('gncGuidanceAnalysis.segmentNoData') }}
    </p>

    <dl class="grid grid-cols-2 gap-x-3 gap-y-1.5 text-[11px]">
      <div>
        <dt class="text-text-secondary">{{ t('gncGuidanceAnalysis.speedProfile') }}</dt>
        <dd class="tabular-nums text-text-primary" data-testid="cruise-speed-profile">
          <template v-if="speedStats">
            {{ fmt(speedStats.min, 0) }} / {{ fmt(speedStats.mean, 0) }} /
            {{ fmt(speedStats.max, 0, ' m/s') }}
          </template>
          <template v-else>—</template>
        </dd>
      </div>
      <div>
        <dt class="text-text-secondary">{{ t('gncGuidanceAnalysis.rangeConsumed') }}</dt>
        <dd class="tabular-nums text-text-primary" data-testid="cruise-range">
          <template v-if="horizontalRangeM !== null">
            {{ fmt(horizontalRangeM / 1000, 2, ' km') }}
          </template>
          <template v-else>
            <span class="text-text-secondary">{{ t('gncGuidanceAnalysis.noHorizontalTrack') }}</span>
          </template>
        </dd>
      </div>
      <div>
        <dt class="text-text-secondary">{{ t('gncGuidanceAnalysis.duration') }}</dt>
        <dd class="tabular-nums text-text-primary">{{ fmt(segment.durationS, 1, ' s') }}</dd>
      </div>
    </dl>
  </div>
</template>
