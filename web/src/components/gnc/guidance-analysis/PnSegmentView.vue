<script setup lang="ts">
/**
 * GUIDANCE_ANALYSIS_COLOCATION_PLAN Phase D — terminal PN segment view.
 *
 * Every number is provenance-tagged (Rule #36): the LOS chart overlays
 * the REAL 6-DOF trace (cyan) on the constant-velocity analytical curve
 * (amber, Rule #34 approximation tag); range/closing/time-to-go come
 * from the trace samples themselves; miss distance is the run's
 * `meta.missDistanceM`. The what-if button calls the existing
 * `/guidance/preview/pn` backend (closed-form Zarchan estimate).
 */
import { computed, ref } from 'vue'
import { useI18n } from '@/i18n/useI18n'
import LosRateChart from '@/components/guidance/LosRateChart.vue'
import ClosingVelocityGauge from '@/components/guidance/ClosingVelocityGauge.vue'
import { vec3Norm } from '@/lib/gncTerminalMetrics'
import { previewPn, type PnPreviewResponse } from '@/api/controlsPreview'
import type { ResolvedSegment } from '@/composables/useGuidanceTimeline'

const { t } = useI18n()

const props = defineProps<{
  segment: ResolvedSegment
  /** Draft PN gain (N′). Undefined → C++ default 3. */
  pnGain?: number | null
  /** Draft accel command cap (m/s²). Undefined → C++ default 100. */
  accelCmdMax?: number | null
  /** Run miss distance from `meta.missDistanceM` (Rule #36). */
  missDistanceM?: number | null
}>()

const N = computed(() => props.pnGain ?? 3)
const accelCap = computed(() => props.accelCmdMax ?? 100)
const accelCapFromDraft = computed(
  () => props.accelCmdMax !== null && props.accelCmdMax !== undefined,
)

// ── Trace projections (all relative to segment activation) ──────────
const losTrace = computed(() => {
  const t0 = props.segment.tStart ?? 0
  const pts: { t: number; losRate: number }[] = []
  for (const s of props.segment.traceSlice) {
    const g = s.guidance
    if (!g?.has_los_los_rate) continue
    const norm = vec3Norm(g.los_los_rate)
    if (!Number.isFinite(norm)) continue
    pts.push({ t: s.t - t0, losRate: norm })
  }
  return pts
})

const firstRangeSample = computed(() => {
  for (const s of props.segment.traceSlice) {
    const g = s.guidance
    if (g?.has_min_range && Number.isFinite(g.min_range_m)) return g.min_range_m
  }
  return null
})

const closingSamples = computed(() => {
  const out: number[] = []
  for (const s of props.segment.traceSlice) {
    const g = s.guidance
    if (g?.has_opn_diagnostics && Number.isFinite(g.opn_closing_speed)) {
      out.push(g.opn_closing_speed)
    }
  }
  return out
})

const lastTimeToGo = computed(() => {
  for (let i = props.segment.traceSlice.length - 1; i >= 0; i -= 1) {
    const g = props.segment.traceSlice[i].guidance
    if (g?.has_time_to_go && Number.isFinite(g.time_to_go)) return g.time_to_go
  }
  return null
})

const firstTimeToGo = computed(() => {
  for (const s of props.segment.traceSlice) {
    const g = s.guidance
    if (g?.has_time_to_go && Number.isFinite(g.time_to_go)) return g.time_to_go
  }
  return null
})

const peakAccelCmd = computed(() => {
  let peak = 0
  for (const s of props.segment.traceSlice) {
    const g = s.guidance
    if (!g?.has_accel_cmd) continue
    const norm = vec3Norm(g.accel_cmd_ned)
    if (Number.isFinite(norm) && norm > peak) peak = norm
  }
  return peak
})

const accelUsageFrac = computed(() =>
  accelCap.value > 0 ? peakAccelCmd.value / accelCap.value : 0,
)

const accelBarColor = computed(() => {
  const f = accelUsageFrac.value
  if (f > 0.95) return 'bg-rose-500'
  if (f > 0.8) return 'bg-amber-500'
  return 'bg-emerald-500'
})

// ── What-if preview (existing backend, closed-form) ──────────────────
const previewState = ref<'idle' | 'loading' | 'done' | 'error'>('idle')
const previewResult = ref<PnPreviewResponse | null>(null)
const previewErrorMsg = ref('')

const canPreview = computed(
  () =>
    firstRangeSample.value !== null &&
    closingSamples.value.length > 0 &&
    losTrace.value.length > 0,
)

async function runPreview(): Promise<void> {
  if (!canPreview.value) return
  previewState.value = 'loading'
  try {
    previewResult.value = await previewPn({
      N: N.value,
      range_m: firstRangeSample.value!,
      closing_velocity_mps: closingSamples.value[0],
      los_rate_rad_s: losTrace.value[0].losRate,
      accel_cmd_max_mps2: accelCap.value,
    })
    previewState.value = 'done'
  } catch (err) {
    previewErrorMsg.value = err instanceof Error ? err.message : String(err)
    previewState.value = 'error'
  }
}

function fmt(v: number | null | undefined, digits = 1, unit = ''): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  return `${v.toFixed(digits)}${unit}`
}
</script>

<template>
  <div class="space-y-3" data-testid="pn-segment-view">
    <h4 class="text-xs font-semibold text-text-primary">
      {{ t('gncGuidanceAnalysis.pnTitle') }}
    </h4>

    <div v-if="losTrace.length >= 2">
      <p class="mb-1 text-[10px] uppercase tracking-wider text-text-secondary">
        {{ t('gncGuidanceAnalysis.losChartTitle') }}
      </p>
      <LosRateChart
        :los-rate0="losTrace[0].losRate"
        :t-go-s="firstTimeToGo ?? segment.durationS ?? 10"
        :N="N"
        :trace-points="losTrace"
      />
    </div>
    <p
      v-else
      class="text-[11px] text-text-secondary"
      data-testid="pn-los-unavailable"
    >
      {{ t('gncGuidanceAnalysis.losTraceUnavailable') }}
    </p>

    <ClosingVelocityGauge
      v-if="firstRangeSample !== null && closingSamples.length > 0"
      :range-m="firstRangeSample"
      :closing-velocity-mps="closingSamples[closingSamples.length - 1]"
    />

    <dl class="grid grid-cols-2 gap-x-3 gap-y-1.5 text-[11px]">
      <div>
        <dt class="text-text-secondary">
          {{ t('gncGuidanceAnalysis.rangeAtActivation') }}
        </dt>
        <dd class="tabular-nums text-text-primary" data-testid="pn-range-activation">
          {{ fmt(firstRangeSample, 0, ' m') }}
          <span class="text-[9px] text-text-secondary">{{ t('gncGuidanceAnalysis.simTruthTag') }}</span>
        </dd>
      </div>
      <div>
        <dt class="text-text-secondary">
          {{ t('gncGuidanceAnalysis.closingAtActivation') }}
        </dt>
        <dd class="tabular-nums text-text-primary">
          {{ fmt(closingSamples[0] ?? null, 1, ' m/s') }}
        </dd>
      </div>
      <div>
        <dt class="text-text-secondary">
          {{ t('gncGuidanceAnalysis.closingAtEnd') }}
        </dt>
        <dd class="tabular-nums text-text-primary">
          {{ fmt(closingSamples[closingSamples.length - 1] ?? null, 1, ' m/s') }}
        </dd>
      </div>
      <div>
        <dt class="text-text-secondary">
          {{ t('gncGuidanceAnalysis.timeToGoLast') }}
        </dt>
        <dd class="tabular-nums text-text-primary">
          {{ fmt(lastTimeToGo, 2, ' s') }}
          <span class="text-[9px] text-text-secondary">{{ t('gncGuidanceAnalysis.timeToGoTag') }}</span>
        </dd>
      </div>
    </dl>

    <div>
      <div class="mb-0.5 flex items-center justify-between text-[11px]">
        <span class="text-text-secondary">{{ t('gncGuidanceAnalysis.accelUsage') }}</span>
        <span class="tabular-nums text-text-primary" data-testid="pn-accel-usage">
          {{ fmt(peakAccelCmd, 1) }} / {{ fmt(accelCap, 0, ' m/s²') }}
        </span>
      </div>
      <div class="h-1.5 w-full overflow-hidden rounded bg-graphite-surface/60">
        <div
          class="h-full rounded"
          :class="accelBarColor"
          :style="{ width: `${Math.min(100, accelUsageFrac * 100).toFixed(1)}%` }"
        />
      </div>
      <p class="mt-0.5 text-[9px] text-text-secondary">
        {{
          accelCapFromDraft
            ? t('gncGuidanceAnalysis.accelCapDraft')
            : t('gncGuidanceAnalysis.accelCapDefault')
        }}
      </p>
    </div>

    <p
      v-if="missDistanceM !== null && missDistanceM !== undefined"
      class="text-[11px]"
      data-testid="pn-miss"
    >
      <span class="text-text-secondary">{{ t('gncGuidanceAnalysis.missBadge') }}:</span>
      <span class="ml-1 font-semibold tabular-nums text-text-primary">
        {{ fmt(missDistanceM, 2, ' m') }}
      </span>
    </p>

    <div>
      <button
        type="button"
        class="rounded border border-line/60 bg-graphite-surface/40 px-2 py-1 text-[11px] text-text-primary transition-colors hover:border-cyan-400/50 disabled:cursor-not-allowed disabled:opacity-50"
        :disabled="!canPreview || previewState === 'loading'"
        data-testid="pn-preview-button"
        @click="runPreview"
      >
        {{
          previewState === 'loading'
            ? t('gncGuidanceAnalysis.previewLoading')
            : t('gncGuidanceAnalysis.previewButton')
        }}
      </button>
      <p v-if="!canPreview" class="mt-1 text-[10px] text-text-secondary">
        {{ t('gncGuidanceAnalysis.previewNeedsTrace') }}
      </p>
      <p
        v-if="previewState === 'done' && previewResult"
        class="mt-1 text-[11px] text-text-primary"
        data-testid="pn-preview-result"
      >
        {{
          t('gncGuidanceAnalysis.previewMiss', {
            miss: previewResult.miss_distance_pred_m.toFixed(1),
          })
        }}
        <span
          v-if="previewResult.accel_in_saturation"
          class="ml-1 rounded bg-amber-500/20 px-1 text-[10px] text-amber-200"
        >
          {{ t('gncGuidanceAnalysis.previewSaturates') }}
        </span>
        <span class="ml-1 text-[9px] text-text-secondary">
          {{ t('gncGuidanceAnalysis.previewTag') }}
        </span>
      </p>
      <p
        v-if="previewState === 'error'"
        class="mt-1 text-[11px] text-rose-300"
      >
        {{ t('gncGuidanceAnalysis.previewError', { msg: previewErrorMsg }) }}
      </p>
    </div>
  </div>
</template>
