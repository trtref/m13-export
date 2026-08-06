<script setup lang="ts">
/**
 * GUIDANCE_ANALYSIS_COLOCATION_PLAN Phase E — generic segment view.
 *
 * For laws without a dedicated analysis (passthrough, seeker-only,
 * etc.): honest entry/exit state from the telemetry slice + guard
 * metadata. No fabricated law-specific KPIs (Rule #36).
 */
import { computed } from 'vue'
import { useI18n } from '@/i18n/useI18n'
import type { ResolvedSegment } from '@/composables/useGuidanceTimeline'

const { t } = useI18n()

const props = defineProps<{ segment: ResolvedSegment }>()

const isBallistic = computed(() => props.segment.lawId === 'passthrough')

const entry = computed(() => props.segment.telemetrySlice[0] ?? null)
const exit = computed(
  () => props.segment.telemetrySlice[props.segment.telemetrySlice.length - 1] ?? null,
)

function fmt(v: number | null | undefined, digits = 1, unit = ''): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  return `${v.toFixed(digits)}${unit}`
}
</script>

<template>
  <div class="space-y-3" data-testid="generic-segment-view">
    <p class="text-[11px] text-text-secondary">
      {{
        isBallistic
          ? t('gncGuidanceAnalysis.ballisticNote')
          : t('gncGuidanceAnalysis.genericNoAnalysis', { law: segment.lawId })
      }}
    </p>

    <dl class="grid grid-cols-2 gap-x-3 gap-y-1.5 text-[11px]">
      <div>
        <dt class="text-text-secondary">{{ t('gncGuidanceAnalysis.duration') }}</dt>
        <dd class="tabular-nums text-text-primary">{{ fmt(segment.durationS, 1, ' s') }}</dd>
      </div>
      <div>
        <dt class="text-text-secondary">{{ t('gncGuidanceAnalysis.exitGuard') }}</dt>
        <dd class="text-text-primary">
          {{ segment.guard }}<template v-if="segment.guardValue !== null">
            = {{ segment.guardValue }}</template>
        </dd>
      </div>
      <template v-if="entry">
        <div>
          <dt class="text-text-secondary">{{ t('gncGuidanceAnalysis.entryState') }}</dt>
          <dd class="tabular-nums text-text-primary" data-testid="generic-entry-state">
            {{ t('gncGuidanceAnalysis.stateAlt') }} {{ fmt(entry.alt, 0, ' m') }} ·
            {{ t('gncGuidanceAnalysis.stateSpeed') }} {{ fmt(entry.speed, 0, ' m/s') }} ·
            {{ t('gncGuidanceAnalysis.statePitch') }} {{ fmt(entry.pitch, 1, '°') }}
          </dd>
        </div>
        <div v-if="exit">
          <dt class="text-text-secondary">{{ t('gncGuidanceAnalysis.exitState') }}</dt>
          <dd class="tabular-nums text-text-primary">
            {{ t('gncGuidanceAnalysis.stateAlt') }} {{ fmt(exit.alt, 0, ' m') }} ·
            {{ t('gncGuidanceAnalysis.stateSpeed') }} {{ fmt(exit.speed, 0, ' m/s') }} ·
            {{ t('gncGuidanceAnalysis.statePitch') }} {{ fmt(exit.pitch, 1, '°') }}
          </dd>
        </div>
      </template>
    </dl>

    <p v-if="!entry" class="text-[11px] text-text-secondary">
      {{ t('gncGuidanceAnalysis.segmentNoData') }}
    </p>
  </div>
</template>
