<script setup lang="ts">
/**
 * GUIDANCE_ANALYSIS_COLOCATION_PLAN Phase F — whole-run summary footer.
 *
 * Sits under the per-segment views: flight time, miss distance
 * (`meta.missDistanceM` — the run truth, Rule #36), impact event, max g,
 * PN activation range and terminal closing speed pulled from the trace.
 */
import { computed } from 'vue'
import { useI18n } from '@/i18n/useI18n'
import { PN_FAMILY_LAW_IDS, type ResolvedTimelineData } from '@/composables/useGuidanceTimeline'

const { t } = useI18n()

const props = defineProps<{
  timeline: ResolvedTimelineData
  missDistanceM?: number | null
  impactEvent?: string | null
  maxG?: number | null
}>()

const pnSegment = computed(() => {
  for (let i = props.timeline.segments.length - 1; i >= 0; i -= 1) {
    const seg = props.timeline.segments[i]
    if (seg.activated && PN_FAMILY_LAW_IDS.has(seg.lawId)) return seg
  }
  return null
})

const pnActivationRangeM = computed(() => {
  const seg = pnSegment.value
  if (!seg) return null
  for (const s of seg.traceSlice) {
    const g = s.guidance
    if (g?.has_min_range && Number.isFinite(g.min_range_m)) return g.min_range_m
  }
  return null
})

const terminalVc = computed(() => {
  const seg = pnSegment.value
  if (!seg) return null
  for (let i = seg.traceSlice.length - 1; i >= 0; i -= 1) {
    const g = seg.traceSlice[i].guidance
    if (g?.has_opn_diagnostics && Number.isFinite(g.opn_closing_speed)) {
      return g.opn_closing_speed
    }
  }
  return null
})

function fmt(v: number | null | undefined, digits = 1, unit = ''): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  return `${v.toFixed(digits)}${unit}`
}
</script>

<template>
  <div
    class="grid grid-cols-3 gap-x-3 gap-y-1.5 border-t border-line/60 pt-2 text-[11px]"
    data-testid="segment-summary-footer"
  >
    <div>
      <dt class="text-text-secondary">{{ t('gncGuidanceAnalysis.footerFlightTime') }}</dt>
      <dd class="tabular-nums text-text-primary">
        {{ fmt(timeline.totalFlightTimeS, 1, ' s') }}
      </dd>
    </div>
    <div>
      <dt class="text-text-secondary">{{ t('gncGuidanceAnalysis.footerMiss') }}</dt>
      <dd class="tabular-nums text-text-primary" data-testid="footer-miss">
        {{ fmt(missDistanceM, 2, ' m') }}
      </dd>
    </div>
    <div>
      <dt class="text-text-secondary">{{ t('gncGuidanceAnalysis.footerEnd') }}</dt>
      <dd class="text-text-primary">{{ impactEvent ?? '—' }}</dd>
    </div>
    <div>
      <dt class="text-text-secondary">{{ t('gncGuidanceAnalysis.footerMaxG') }}</dt>
      <dd class="tabular-nums text-text-primary">{{ fmt(maxG, 1, ' g') }}</dd>
    </div>
    <div>
      <dt class="text-text-secondary">{{ t('gncGuidanceAnalysis.footerPnActivation') }}</dt>
      <dd class="tabular-nums text-text-primary">{{ fmt(pnActivationRangeM, 0, ' m') }}</dd>
    </div>
    <div>
      <dt class="text-text-secondary">{{ t('gncGuidanceAnalysis.footerTerminalVc') }}</dt>
      <dd class="tabular-nums text-text-primary">{{ fmt(terminalVc, 1, ' m/s') }}</dd>
    </div>
  </div>
</template>
