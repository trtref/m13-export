<script setup lang="ts">
/**
 * GcsCompareView — side-by-side analysis of 2..6 flights.
 *
 *  • Reads `?ids=a,b,c` from the URL — bookmarkable + shareable comparisons.
 *  • Renders one column per flight, one row per KPI, with delta vs baseline
 *    color-coded (green = better, amber = neutral, red = worse).
 *  • Aggregates rule-fired recommendations into a "shared findings" panel
 *    that shows which flights triggered each rule.
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Loader2,
  GitCompareArrows,
  ChevronLeft,
  AlertTriangle,
  Lightbulb,
  CheckCircle2,
  Wrench,
  Target,
  X,
  Download,
  Sigma,
} from 'lucide-vue-next'
import {
  downloadComparisonPdf,
  fetchComparison,
  fetchPairedMc,
} from '@/api/gcs'
import type {
  ComparisonReport,
  PairedMcReport,
} from '@/api/gcs'
import GoldenScenarioPicker from '@/components/golden/GoldenScenarioPicker.vue'
import {
  fetchGoldenScenario,
  type GoldenScenario,
} from '@/api/golden'
import { t } from '@/i18n/useI18n'
import { useToastStore } from '@/stores/useToastStore'

const route = useRoute()
const router = useRouter()
const toasts = useToastStore()

const loading = ref(true)
const report = ref<ComparisonReport | null>(null)

const idsFromUrl = computed<string[]>(() => {
  const raw = (route.query.ids as string | undefined) ?? ''
  return raw.split(',').map((s) => s.trim()).filter(Boolean)
})

async function load() {
  if (idsFromUrl.value.length < 2) {
    toasts.error(t('gcs.toastNeed2'), t('gcs.toastNeed2Hint'))
    loading.value = false
    return
  }
  loading.value = true
  try {
    report.value = await fetchComparison(idsFromUrl.value)
    pairedAssignment.value = {}
    pairedReport.value = null
  } catch (e: unknown) {
    toasts.error(t('gcs.toastComparisonFailed'), (e as Error).message)
  } finally {
    loading.value = false
  }
}
onMounted(load)
watch(idsFromUrl, load)

// ── R3.11.4 — Paired Monte Carlo (positional pairing across two groups) ─
// Each flight column is assigned to Group A (baseline), Group B (challenger),
// or excluded. The endpoint demands equal-length groups; the UI keeps the
// operator honest by surfacing the imbalance + disabling the compute button
// until the split is valid (≥ 2 on each side, equal length).
type PairedGroup = 'A' | 'B' | null
const pairedAssignment = ref<Record<string, PairedGroup>>({})
const pairedLoading = ref(false)
const pairedReport = ref<PairedMcReport | null>(null)

const groupAIds = computed<string[]>(() =>
  (report.value?.columns ?? [])
    .filter((c) => pairedAssignment.value[c.flightId] === 'A')
    .map((c) => c.flightId),
)
const groupBIds = computed<string[]>(() =>
  (report.value?.columns ?? [])
    .filter((c) => pairedAssignment.value[c.flightId] === 'B')
    .map((c) => c.flightId),
)
const pairedSplitValid = computed<boolean>(
  () =>
    groupAIds.value.length >= 2
    && groupAIds.value.length === groupBIds.value.length
    && groupAIds.value.length <= 50,
)

function suggestPairedSplit() {
  const cols = report.value?.columns ?? []
  if (cols.length < 4) return
  // Default split: first half → A, second half → B. The operator can override
  // any column by tapping the A / B / — pill in the matrix header.
  const half = Math.floor(cols.length / 2)
  const next: Record<string, PairedGroup> = {}
  cols.forEach((col, i) => {
    if (i < half) next[col.flightId] = 'A'
    else if (i < 2 * half) next[col.flightId] = 'B'
    else next[col.flightId] = null
  })
  pairedAssignment.value = next
  pairedReport.value = null
}

function cyclePairedGroup(flightId: string) {
  const cur = pairedAssignment.value[flightId] ?? null
  const next: PairedGroup = cur === null ? 'A' : cur === 'A' ? 'B' : null
  pairedAssignment.value = { ...pairedAssignment.value, [flightId]: next }
  pairedReport.value = null
}

async function computePairedMc() {
  if (!pairedSplitValid.value) return
  pairedLoading.value = true
  try {
    pairedReport.value = await fetchPairedMc(groupAIds.value, groupBIds.value)
  } catch (e: unknown) {
    toasts.error(t('gcs.toastPairedFailed'), (e as Error).message)
  } finally {
    pairedLoading.value = false
  }
}

// ── R3.11.5 — PDF export ───────────────────────────────────────────────
const pdfLoading = ref(false)
async function exportPdf() {
  if (!report.value || idsFromUrl.value.length < 2) return
  pdfLoading.value = true
  try {
    const paired = pairedSplitValid.value && pairedReport.value
      ? { groupA: groupAIds.value, groupB: groupBIds.value }
      : undefined
    const { blob, filename, canonicalSha256 } = await downloadComparisonPdf(
      idsFromUrl.value,
      paired,
    )
    const objUrl = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = objUrl
    a.download = filename
    a.click()
    setTimeout(() => URL.revokeObjectURL(objUrl), 1000)
    if (canonicalSha256) {
      toasts.info(t('gcs.toastPdfGenerated'), t('gcs.toastPdfSha', { sha: canonicalSha256.slice(0, 12) }))
    }
  } catch (e: unknown) {
    toasts.error(t('gcs.toastPdfFailed'), (e as Error).message)
  } finally {
    pdfLoading.value = false
  }
}

// Phase 11.4.6 — Fleet Golden overlay (reference trajectory). Picking a
// scenario fetches its metadata so the engineer can sanity-check rocket
// id + apogee against their flights without leaving the compare view.
const goldenScenarioId = ref<string | null>(null)
const goldenLoading = ref(false)
const goldenMetadata = ref<GoldenScenario | null>(null)
const goldenError = ref<string | null>(null)

// If every compared flight uses the same rocket id we can pre-filter the
// picker to that rocket's scenarios — otherwise show the full fleet.
const pickerRocketFilter = computed<string | null>(() => {
  if (!report.value || report.value.columns.length === 0) return null
  const first = report.value.columns[0].rocketId
  return report.value.columns.every((c) => c.rocketId === first) ? first : null
})

async function loadGoldenMetadata(scenarioId: string) {
  goldenLoading.value = true
  goldenError.value = null
  try {
    goldenMetadata.value = await fetchGoldenScenario(scenarioId)
  } catch (e) {
    goldenError.value = e instanceof Error ? e.message : String(e)
    goldenMetadata.value = null
  } finally {
    goldenLoading.value = false
  }
}

function clearGolden() {
  goldenScenarioId.value = null
  goldenMetadata.value = null
  goldenError.value = null
}

watch(goldenScenarioId, (id) => {
  if (id) {
    loadGoldenMetadata(id)
  } else {
    goldenMetadata.value = null
    goldenError.value = null
  }
})

// ── Display helpers ─────────────────────────────────────────────────────
const kpiLabels: Record<string, { label: string; unit: string; better: 'higher' | 'lower' | 'neutral' }> = {
  peakAltitudeM: { label: t('gcs.cmpPeakAltitude'), unit: 'm', better: 'higher' },
  apogeeT: { label: t('gcs.kpiApogeeT'), unit: 's', better: 'neutral' },
  maxSpeedMps: { label: t('gcs.kpiMaxSpeed'), unit: 'm/s', better: 'higher' },
  maxG: { label: t('gcs.kpiMaxG'), unit: '', better: 'lower' },
  maxQpa: { label: t('gcs.kpiMaxDynQ'), unit: 'Pa', better: 'lower' },
  maxPitchDevDeg: { label: t('gcs.cmpPitchDevPeak'), unit: '°', better: 'lower' },
  rmsPitchDevDeg: { label: t('gcs.cmpPitchDevRms'), unit: '°', better: 'lower' },
  boostDurationS: { label: t('gcs.cmpBoostDuration'), unit: 's', better: 'neutral' },
  impulseProxy: { label: t('gcs.cmpImpulse'), unit: 'm', better: 'higher' },
}

function formatVal(v: number | null, unit: string): string {
  if (v === null || v === undefined) return '—'
  const abs = Math.abs(v)
  const digits = abs >= 100 ? 0 : abs >= 10 ? 1 : 2
  return `${v.toFixed(digits)}${unit ? ` ${unit}` : ''}`
}

function deltaClass(key: string, pct: number | null): string {
  if (pct === null || Math.abs(pct) < 0.5) return 'text-text-muted'
  const direction = kpiLabels[key]?.better ?? 'neutral'
  if (direction === 'neutral') return 'text-text-secondary'
  const goodSign = direction === 'higher' ? pct > 0 : pct < 0
  return goodSign ? 'text-success' : 'text-warning'
}

function formatDelta(pct: number | null): string {
  if (pct === null) return ''
  const sign = pct > 0 ? '+' : ''
  return `${sign}${pct.toFixed(1)}%`
}

// Compact p-value display: scientific notation for very small values,
// 3 decimals otherwise; ``—`` when the test couldn't be computed.
function formatPValue(p: number | null): string {
  if (p === null || p === undefined) return '—'
  if (p < 1e-4) return '<1e-4'
  if (p < 1e-3) return p.toExponential(1)
  return p.toFixed(3)
}

const sevIcon = {
  warn: AlertTriangle,
  advice: Lightbulb,
  info: CheckCircle2,
}
const sevClass = {
  warn: 'text-warning border-warning/30 bg-warning/[0.06]',
  advice: 'text-accent border-accent/30 bg-accent/[0.06]',
  info: 'text-text-secondary border-text-muted/30 bg-graphite-deeper/40',
}
</script>

<template>
  <div class="mx-auto max-w-7xl space-y-10 px-6 pb-24 pt-24">
    <!-- Loading -->
    <div v-if="loading" class="grid place-items-center py-32">
      <Loader2 :size="20" :stroke-width="1.5" class="animate-spin text-text-muted" />
    </div>

    <template v-else-if="report && report.columns.length >= 2">
      <!-- Header -->
      <header class="flex flex-wrap items-end justify-between gap-4 border-b border-line pb-8">
        <div class="space-y-3">
          <div class="inline-flex items-center gap-2 text-2xs text-text-muted">
            <GitCompareArrows :size="12" :stroke-width="1.6" />
            <span>{{ t('gcs.flightComparison') }}</span>
          </div>
          <h1
            class="font-display font-light tracking-tighter text-text-primary"
            style="font-size: clamp(1.8rem, 3.5vw, 2.5rem); letter-spacing: -0.025em;"
          >
            {{ t('gcs.runsSideBySide', { n: report.columns.length }) }}
          </h1>
          <p class="max-w-md text-sm font-light leading-relaxed text-text-secondary">
            {{ t('gcs.compareSubtitlePre') }}<span class="font-mono">±0.5%</span>{{ t('gcs.compareSubtitlePost') }}
          </p>
        </div>
        <div class="flex items-center gap-3">
          <button
            class="inline-flex items-center gap-2 rounded-full border border-line bg-graphite-deeper/40 px-4 py-2 text-2xs text-text-secondary transition-colors hover:text-text-primary disabled:opacity-50 disabled:cursor-not-allowed"
            :disabled="pdfLoading || !report"
            data-testid="compare-export-pdf-btn"
            @click="exportPdf"
          >
            <Loader2
              v-if="pdfLoading"
              :size="13"
              :stroke-width="1.6"
              class="animate-spin"
            />
            <Download v-else :size="13" :stroke-width="1.6" />
            <span>{{ pdfLoading ? t('gcs.generating') : t('gcs.exportPdf') }}</span>
          </button>
          <button
            class="inline-flex items-center gap-2 text-2xs text-text-muted transition-colors hover:text-text-primary"
            @click="router.push({ name: 'gcs.list' })"
          >
            <ChevronLeft :size="11" :stroke-width="1.6" />
            <span>{{ t('gcs.backToFlights') }}</span>
          </button>
        </div>
      </header>

      <!-- Fleet Golden overlay (J-11.4.6) ---------------------------- -->
      <section
        class="rounded-lg border border-line bg-graphite-surface/30 p-5 space-y-4"
        data-testid="golden-overlay-panel"
      >
        <div class="flex items-baseline justify-between">
          <div class="inline-flex items-center gap-2 text-2xs text-text-muted">
            <Target :size="12" :stroke-width="1.6" />
            <span>{{ t('gcs.referenceGolden') }}</span>
          </div>
          <span class="font-mono text-3xs text-text-muted">/api/golden/{id}/log.csv</span>
        </div>

        <div class="grid gap-4 sm:grid-cols-2 sm:items-end">
          <GoldenScenarioPicker
            v-model="goldenScenarioId"
            :rocket-id="pickerRocketFilter"
            test-id-suffix="compare"
          />
          <button
            v-if="goldenScenarioId"
            class="justify-self-start inline-flex items-center gap-1.5 text-2xs text-text-muted transition-colors hover:text-text-primary"
            @click="clearGolden"
          >
            <X :size="11" :stroke-width="1.6" />
            <span>{{ t('gcs.clear') }}</span>
          </button>
        </div>

        <div
          v-if="goldenLoading"
          class="font-mono text-3xs text-text-muted"
        >
          {{ t('gcs.loadingScenario') }}
        </div>

        <div
          v-else-if="goldenMetadata"
          class="grid grid-cols-2 sm:grid-cols-4 gap-x-6 gap-y-3 pt-2 border-t border-line/60"
          data-testid="golden-metadata-card"
        >
          <div>
            <div class="text-2xs text-text-muted">{{ t('gcs.goldenRocket') }}</div>
            <div class="mt-1 font-display text-md text-text-primary">
              {{ goldenMetadata.rocket_id }}
            </div>
          </div>
          <div>
            <div class="text-2xs text-text-muted">{{ t('gcs.goldenPitch') }}</div>
            <div class="mt-1 font-display text-md tabular-nums text-text-primary">
              {{ goldenMetadata.launch_pitch_deg.toFixed(0) }}°
            </div>
          </div>
          <div>
            <div class="text-2xs text-text-muted">{{ t('gcs.goldenApogee') }}</div>
            <div class="mt-1 font-display text-md tabular-nums text-text-primary">
              {{ goldenMetadata.achieved_apogee_m.toFixed(0) }} m
            </div>
          </div>
          <div>
            <div class="text-2xs text-text-muted">{{ t('gcs.goldenSha') }}</div>
            <div class="mt-1 font-mono text-2xs tabular-nums text-text-secondary">
              {{ goldenMetadata.sha256.slice(0, 12) }}…
            </div>
          </div>
        </div>

        <p
          v-else-if="goldenError"
          class="font-mono text-3xs text-danger"
        >
          {{ goldenError }}
        </p>
        <p v-else class="text-2xs leading-relaxed text-text-muted">
          {{ t('gcs.goldenHint') }}
        </p>
      </section>

      <!-- Comparison matrix -->
      <section class="overflow-x-auto rounded-lg border border-line bg-graphite-surface/30">
        <table class="w-full text-sm">
          <thead>
            <tr class="border-b border-line">
              <th class="sticky left-0 z-10 bg-graphite-surface/95 px-4 py-3 text-left text-2xs text-text-muted">
                {{ t('gcs.metric') }}
              </th>
              <th
                v-for="(col, i) in report.columns"
                :key="col.flightId"
                class="px-4 py-3 text-left align-bottom"
              >
                <div class="flex flex-col gap-1">
                  <span
                    v-if="i === 0"
                    class="self-start rounded-full bg-text-primary/90 px-2 py-0.5 text-2xs text-graphite-deeper"
                  >
                    {{ t('gcs.baseline') }}
                  </span>
                  <span class="font-display text-md font-medium text-text-primary">
                    {{ col.missionName }}
                  </span>
                  <span class="font-mono text-3xs tabular-nums text-text-muted">
                    {{ col.rocketId }} · {{ col.status }}
                  </span>
                </div>
              </th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="row in report.deltas"
              :key="row.key"
              class="border-b border-line/50 last:border-b-0 hover:bg-graphite-deeper/20"
            >
              <td class="sticky left-0 bg-graphite-surface/95 px-4 py-3 text-2xs text-text-secondary">
                {{ kpiLabels[row.key]?.label ?? row.key }}
              </td>
              <td
                v-for="(cell, i) in row.values"
                :key="i"
                class="px-4 py-3"
              >
                <div class="font-display text-md tabular-nums text-text-primary">
                  {{ formatVal(cell.value, kpiLabels[row.key]?.unit ?? '') }}
                </div>
                <div
                  v-if="i > 0"
                  class="mt-0.5 font-mono text-3xs tabular-nums"
                  :class="deltaClass(row.key, cell.deltaPct)"
                >
                  {{ formatDelta(cell.deltaPct) }}
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- Paired Monte Carlo (R3.11.4) ------------------------------- -->
      <section
        v-if="report.columns.length >= 4"
        class="rounded-lg border border-line bg-graphite-surface/30 p-5 space-y-4"
        data-testid="paired-mc-panel"
      >
        <div class="flex flex-wrap items-end justify-between gap-3">
          <div class="space-y-2">
            <div class="inline-flex items-center gap-2 text-2xs text-text-muted">
              <Sigma :size="12" :stroke-width="1.6" />
              <span>{{ t('gcs.pairedMc') }}</span>
            </div>
            <div class="font-display text-md text-text-primary">
              {{ t('gcs.algoEffect') }}
            </div>
            <p class="max-w-xl text-2xs leading-relaxed text-text-muted">
              {{ t('gcs.pairedMcBody') }}
            </p>
          </div>
          <div class="flex items-center gap-2">
            <button
              class="rounded-full border border-line bg-graphite-deeper/40 px-3 py-1.5 text-2xs text-text-secondary transition-colors hover:text-text-primary"
              data-testid="paired-mc-suggest-btn"
              @click="suggestPairedSplit"
            >
              {{ t('gcs.autoSplit') }}
            </button>
            <button
              class="inline-flex items-center gap-2 rounded-full border border-accent/40 bg-accent/10 px-3 py-1.5 text-2xs text-accent transition-colors hover:bg-accent/20 disabled:opacity-50 disabled:cursor-not-allowed"
              :disabled="!pairedSplitValid || pairedLoading"
              data-testid="paired-mc-compute-btn"
              @click="computePairedMc"
            >
              <Loader2
                v-if="pairedLoading"
                :size="12"
                :stroke-width="1.6"
                class="animate-spin"
              />
              <Sigma v-else :size="12" :stroke-width="1.6" />
              <span>{{ pairedLoading ? t('gcs.computing') : t('gcs.compute') }}</span>
            </button>
          </div>
        </div>

        <!-- Group assignment chips ------------------------------------ -->
        <div class="flex flex-wrap gap-2" data-testid="paired-mc-group-chips">
          <button
            v-for="col in report.columns"
            :key="col.flightId"
            class="group inline-flex items-center gap-2 rounded-full border px-3 py-1 text-2xs transition-colors"
            :class="{
              'border-accent/60 bg-accent/15 text-accent': pairedAssignment[col.flightId] === 'A',
              'border-success/60 bg-success/10 text-success': pairedAssignment[col.flightId] === 'B',
              'border-line bg-graphite-deeper/40 text-text-muted hover:text-text-primary':
                !pairedAssignment[col.flightId],
            }"
            :data-testid="`paired-mc-chip-${col.flightId}`"
            @click="cyclePairedGroup(col.flightId)"
          >
            <span class="font-mono uppercase tracking-wide">
              {{ pairedAssignment[col.flightId] ?? '—' }}
            </span>
            <span class="font-display">{{ col.missionName }}</span>
            <span class="font-mono text-3xs text-text-muted/80">
              {{ col.flightId.slice(0, 6) }}
            </span>
          </button>
        </div>

        <!-- Split validity hint --------------------------------------- -->
        <div
          v-if="!pairedSplitValid"
          class="font-mono text-3xs text-text-muted"
          data-testid="paired-mc-split-hint"
        >
          {{ t('gcs.splitHint', { a: groupAIds.length, b: groupBIds.length }) }}
        </div>

        <!-- Results table --------------------------------------------- -->
        <div
          v-if="pairedReport"
          class="space-y-3 pt-1"
          data-testid="paired-mc-results"
        >
          <div class="font-mono text-3xs text-text-muted">
            {{ t('gcs.nRequestedUsed', { req: pairedReport.nPairsRequested, used: pairedReport.nPairsUsed }) }}
          </div>
          <div
            v-for="warning in pairedReport.warnings"
            :key="warning"
            class="rounded-md border border-warning/40 bg-warning/5 px-3 py-2 font-mono text-3xs text-warning"
            data-testid="paired-mc-warning"
          >
            ⚠ {{ warning }}
          </div>
          <div class="overflow-x-auto rounded border border-line">
            <table class="w-full text-sm" data-testid="paired-mc-table">
              <thead>
                <tr class="border-b border-line bg-graphite-deeper/40">
                  <th class="px-3 py-2 text-left text-2xs text-text-muted">{{ t('gcs.thKpi') }}</th>
                  <th class="px-3 py-2 text-right text-2xs text-text-muted">{{ t('gcs.thN') }}</th>
                  <th class="px-3 py-2 text-right text-2xs text-text-muted">{{ t('gcs.thMeanA') }}</th>
                  <th class="px-3 py-2 text-right text-2xs text-text-muted">{{ t('gcs.thMeanB') }}</th>
                  <th class="px-3 py-2 text-right text-2xs text-text-muted">Δ (B−A)</th>
                  <th class="px-3 py-2 text-right text-2xs text-text-muted">95% CI</th>
                  <th class="px-3 py-2 text-right text-2xs text-text-muted">p</th>
                  <th class="px-3 py-2 text-center text-2xs text-text-muted">{{ t('gcs.thSig') }}</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="kpi in pairedReport.kpis"
                  :key="kpi.key"
                  class="border-b border-line/50 last:border-b-0"
                  :class="kpi.significant5pct ? 'bg-success/5' : ''"
                  :data-testid="`paired-mc-row-${kpi.key}`"
                >
                  <td class="px-3 py-2 text-2xs text-text-secondary">
                    {{ kpi.label }}
                    <span v-if="kpi.unit" class="text-text-muted">({{ kpi.unit }})</span>
                  </td>
                  <td class="px-3 py-2 text-right font-mono text-2xs tabular-nums text-text-primary">
                    {{ kpi.n }}
                  </td>
                  <td class="px-3 py-2 text-right font-mono text-2xs tabular-nums text-text-primary">
                    {{ kpi.meanA === null ? '—' : kpi.meanA.toFixed(2) }}
                  </td>
                  <td class="px-3 py-2 text-right font-mono text-2xs tabular-nums text-text-primary">
                    {{ kpi.meanB === null ? '—' : kpi.meanB.toFixed(2) }}
                  </td>
                  <td class="px-3 py-2 text-right font-mono text-2xs tabular-nums text-text-primary">
                    {{ kpi.meanDelta === null ? '—' : kpi.meanDelta.toFixed(2) }}
                  </td>
                  <td class="px-3 py-2 text-right font-mono text-3xs tabular-nums text-text-muted">
                    <template v-if="kpi.ci95Low !== null && kpi.ci95High !== null">
                      [{{ kpi.ci95Low.toFixed(2) }}, {{ kpi.ci95High.toFixed(2) }}]
                    </template>
                    <template v-else>—</template>
                  </td>
                  <td class="px-3 py-2 text-right font-mono text-2xs tabular-nums text-text-primary">
                    {{ formatPValue(kpi.pValue) }}
                  </td>
                  <td class="px-3 py-2 text-center font-mono text-2xs">
                    <span v-if="kpi.significant5pct" class="text-success">✓</span>
                    <span v-else-if="kpi.significant5pct === false" class="text-text-muted">·</span>
                    <span v-else class="text-text-muted">—</span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </section>

      <!-- Shared recommendations -->
      <section class="space-y-4">
        <div class="flex items-end justify-between border-b border-line pb-3">
          <div>
            <div class="text-2xs text-text-muted">
              {{ t('gcs.sharedFindings') }}
            </div>
            <div class="mt-1 font-display text-md text-text-primary">
              {{ t('gcs.uniqueRecs', { n: report.recommendationsSummary.length }) }}
            </div>
          </div>
        </div>

        <div
          v-if="report.recommendationsSummary.length === 0"
          class="rounded-2xl border border-dashed border-line p-8 text-center"
        >
          <CheckCircle2 :size="22" :stroke-width="1.4" class="mx-auto text-success" />
          <div class="mt-2 text-2xs text-text-muted">
            {{ t('gcs.allWithinEnvelopes') }}
          </div>
        </div>

        <article
          v-for="(rec, i) in report.recommendationsSummary"
          :key="i"
          class="rounded-2xl border p-5"
          :class="sevClass[rec.severity]"
        >
          <div class="flex items-start gap-4">
            <component
              :is="sevIcon[rec.severity]"
              :size="18"
              :stroke-width="1.5"
              class="mt-0.5"
            />
            <div class="flex-1 space-y-2">
              <div class="flex flex-wrap items-center gap-2">
                <span class="text-2xs">
                  {{ rec.severity }}
                </span>
                <span
                  v-for="t in rec.tags"
                  :key="t"
                  class="rounded-full border border-line px-2 py-0.5 text-2xs text-text-muted"
                >
                  {{ t }}
                </span>
                <span class="rounded-full border border-line px-2 py-0.5 font-mono text-3xs tabular-nums text-text-muted">
                  {{ t('gcs.firedIn', { n: rec.fired_in.length, m: report.columns.length }) }}
                </span>
              </div>
              <h3 class="font-display text-md font-medium text-text-primary">
                {{ rec.title }}
              </h3>
              <div
                v-if="rec.action"
                class="mt-2 inline-flex items-start gap-2 rounded-md border border-line bg-graphite-deeper/40 px-3 py-2 font-mono text-3xs leading-relaxed text-text-primary"
              >
                <Wrench :size="11" :stroke-width="1.6" class="mt-0.5 text-accent" />
                <span>{{ rec.action }}</span>
              </div>
            </div>
          </div>
        </article>
      </section>
    </template>

    <div v-else class="grid place-items-center py-32 text-center">
      <div class="text-2xs text-text-muted">
        {{ t('gcs.noFlightsToCompare') }}
      </div>
      <button
        class="mt-4 inline-flex items-center gap-2 rounded-full border border-line px-4 py-1.5 text-2xs text-text-muted transition-colors hover:text-text-primary"
        @click="router.push({ name: 'gcs.list' })"
      >
        <ChevronLeft :size="11" :stroke-width="1.6" />
        <span>{{ t('gcs.openFlightList') }}</span>
      </button>
    </div>
  </div>
</template>
