<script setup lang="ts">
/**
 * GUIDANCE_ANALYSIS_COLOCATION_PLAN Phase E — boost-alt-hold segment view.
 *
 * Target-altitude source is disclosed (Rule #36/#88): draft value when
 * authored, otherwise the C++ default (200 m). Error stats come from
 * the run's telemetry slice — the truth, not the command.
 */
import { computed } from 'vue'
import { useI18n } from '@/i18n/useI18n'
import SegmentSparkline from './SegmentSparkline.vue'
import type { ResolvedSegment } from '@/composables/useGuidanceTimeline'

const { t } = useI18n()

const props = defineProps<{
  segment: ResolvedSegment
  /** Draft boost-alt-hold target altitude (m); null/undefined → C++ default. */
  targetAltitudeM?: number | null
}>()

const CPP_DEFAULT_ALT_M = 200

const target = computed(() => props.targetAltitudeM ?? CPP_DEFAULT_ALT_M)
const fromDraft = computed(
  () => props.targetAltitudeM !== null && props.targetAltitudeM !== undefined,
)

const errorSeries = computed(() =>
  props.segment.telemetrySlice
    .filter((s) => Number.isFinite(s.alt))
    .map((s) => ({ t: s.t, v: s.alt - target.value })),
)

const meanAbsError = computed(() => {
  const pts = errorSeries.value
  if (pts.length === 0) return null
  return pts.reduce((acc, p) => acc + Math.abs(p.v), 0) / pts.length
})

const peakError = computed(() => {
  const pts = errorSeries.value
  if (pts.length === 0) return null
  return pts.reduce((acc, p) => Math.max(acc, Math.abs(p.v)), 0)
})

function fmt(v: number | null, digits = 1, unit = ''): string {
  if (v === null || !Number.isFinite(v)) return '—'
  return `${v.toFixed(digits)}${unit}`
}
</script>

<template>
  <div class="space-y-3" data-testid="alt-hold-segment-view">
    <h4 class="text-xs font-semibold text-text-primary">
      {{ t('gncGuidanceAnalysis.altHoldTitle') }}
    </h4>

    <dl class="grid grid-cols-2 gap-x-3 gap-y-1.5 text-[11px]">
      <div>
        <dt class="text-text-secondary">{{ t('gncGuidanceAnalysis.targetAltitude') }}</dt>
        <dd class="tabular-nums text-text-primary" data-testid="alt-hold-target">
          {{ fmt(target, 0, ' m') }}
          <span class="text-[9px] text-text-secondary">
            {{
              fromDraft
                ? t('gncGuidanceAnalysis.targetSourceDraft')
                : t('gncGuidanceAnalysis.targetSourceDefault')
            }}
          </span>
        </dd>
      </div>
      <div>
        <dt class="text-text-secondary">{{ t('gncGuidanceAnalysis.timeInHold') }}</dt>
        <dd class="tabular-nums text-text-primary">
          {{ fmt(segment.durationS, 1, ' s') }}
        </dd>
      </div>
      <div>
        <dt class="text-text-secondary">{{ t('gncGuidanceAnalysis.meanAbsError') }}</dt>
        <dd class="tabular-nums text-text-primary" data-testid="alt-hold-mean-error">
          {{ fmt(meanAbsError, 1, ' m') }}
        </dd>
      </div>
      <div>
        <dt class="text-text-secondary">{{ t('gncGuidanceAnalysis.peakError') }}</dt>
        <dd class="tabular-nums text-text-primary">
          {{ fmt(peakError, 1, ' m') }}
        </dd>
      </div>
    </dl>

    <div v-if="errorSeries.length >= 2">
      <p class="mb-0.5 text-[10px] uppercase tracking-wider text-text-secondary">
        {{ t('gncGuidanceAnalysis.altErrorChart') }}
      </p>
      <SegmentSparkline
        :points="errorSeries"
        :reference="0"
        :aria-label="t('gncGuidanceAnalysis.altErrorChart')"
      />
    </div>
    <p v-else class="text-[11px] text-text-secondary">
      {{ t('gncGuidanceAnalysis.segmentNoData') }}
    </p>
  </div>
</template>
