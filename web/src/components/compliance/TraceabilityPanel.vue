<script setup lang="ts">
/**
 * Tier 1.9 — Test Traceability Matrix panel.
 *
 * Renders the rollup served by `/api/compliance/traceability/summary`:
 *
 *   1. KPI ribbon — total SRs, traced %, gap counts.
 *   2. DAL × status heatmap — 4 rows (DAL A→D) × 4 cols (status).
 *      Reuses the same `statusClass()` colour palette as the AIAA /
 *      DO-178C heatmaps so the dashboard reads consistently.
 *   3. Top-20 severity-sorted gap table.
 *   4. ⚠️ Orphan @req refs panel — typo'd SR ids in @req tags
 *      pointing at non-existent SRs (regression hint).
 *
 * Per User Rule #3 (backend-first): nothing here is computed
 * client-side. The backend tool emits the matrix; the endpoint
 * serves it; the panel only formats.
 *
 * @req SR-TRACEABILITY-001
 */
import { computed, onMounted, ref } from 'vue'
import {
  fetchTraceabilitySummary,
  statusClass,
  statusSymbol,
  traceabilityCellStatus,
  type TraceabilitySummary,
  type TraceabilityStatus,
} from '@/api/compliance'
import { t } from '@/i18n/useI18n'

const summary = ref<TraceabilitySummary | null>(null)
const error = ref<string | null>(null)
const loading = ref<boolean>(false)

const STATUSES: TraceabilityStatus[] = [
  'traced',
  'test_missing',
  'component_missing',
  'orphan',
]
const STATUS_LABELS = computed<Record<TraceabilityStatus, string>>(() => ({
  traced: t('traceability.stTraced'),
  test_missing: t('traceability.stTestMissing'),
  component_missing: t('traceability.stComponentMissing'),
  orphan: t('traceability.stOrphan'),
}))
const DALS = ['A', 'B', 'C', 'D']

async function load(): Promise<void> {
  loading.value = true
  error.value = null
  try {
    summary.value = await fetchTraceabilitySummary()
  } catch (e: unknown) {
    error.value = (e as Error)?.message ?? String(e)
  } finally {
    loading.value = false
  }
}

const tracedTotal = computed<number>(() =>
  summary.value?.status_totals.traced ?? 0,
)
const orphanTotal = computed<number>(() =>
  summary.value?.status_totals.orphan ?? 0,
)
const testMissingTotal = computed<number>(() =>
  summary.value?.status_totals.test_missing ?? 0,
)
const componentMissingTotal = computed<number>(() =>
  summary.value?.status_totals.component_missing ?? 0,
)

function tracedPctClass(pct: number): string {
  if (pct >= 75) return 'text-emerald-300'
  if (pct >= 50) return 'text-amber-300'
  return 'text-rose-300'
}

function severityColor(severity: number): string {
  if (severity >= 70) return 'text-rose-300'
  if (severity >= 30) return 'text-amber-300'
  return 'text-text-secondary'
}

function dalRowSeverity(dal: string): number {
  if (!summary.value) return 0
  const row = summary.value.dal_status_grid[dal]
  if (!row) return 0
  return (row.orphan ?? 0) * 4 + (row.test_missing ?? 0) * 2 + (row.component_missing ?? 0)
}

onMounted(() => {
  void load()
})
</script>

<template>
  <section
    class="rounded-lg border border-line bg-graphite-deep p-4"
    data-testid="traceability-panel"
  >
    <header class="mb-3 flex items-center gap-2">
      <h2 class="font-display text-sm uppercase tracking-wider text-text-primary">
        {{ t('traceability.title') }}
      </h2>
      <span class="font-mono text-3xs text-text-muted">Tier 1.9 · DO-178C §6.5</span>
      <button
        type="button"
        class="ml-auto rounded border border-line bg-graphite-deeper px-2 py-0.5 font-mono text-2xs text-text-secondary hover:border-accent hover:text-accent"
        @click="load"
      >{{ t('traceability.refresh') }}</button>
    </header>

    <div v-if="loading" class="font-mono text-2xs text-text-muted">{{ t('traceability.loading') }}</div>

    <div
      v-else-if="error"
      class="rounded-md border border-rose-500/40 bg-rose-500/[0.05] px-3 py-2 font-mono text-2xs text-rose-300"
    >
      {{ t('traceability.loadFailed', { error }) }}
    </div>

    <template v-else-if="summary">
      <!-- KPI ribbon -->
      <div
        class="mb-4 grid grid-cols-2 gap-3 md:grid-cols-5"
        data-testid="traceability-kpis"
      >
        <div class="rounded border border-line bg-graphite-deeper px-3 py-2">
          <div class="font-mono text-3xs text-text-muted">{{ t('traceability.totalSrs') }}</div>
          <div class="font-display text-lg text-text-primary">
            {{ summary.total_srs }}
          </div>
        </div>
        <div class="rounded border border-line bg-graphite-deeper px-3 py-2">
          <div class="font-mono text-3xs text-text-muted">{{ t('traceability.traced') }}</div>
          <div
            class="font-display text-lg"
            :class="tracedPctClass(summary.traced_pct)"
          >
            {{ summary.traced_pct }}%
          </div>
          <div class="font-mono text-3xs text-text-muted">{{ t('traceability.srsCount', { n: tracedTotal }) }}</div>
        </div>
        <div class="rounded border border-line bg-graphite-deeper px-3 py-2">
          <div class="font-mono text-3xs text-text-muted">{{ t('traceability.testMissing') }}</div>
          <div class="font-display text-lg text-amber-300">
            {{ testMissingTotal }}
          </div>
        </div>
        <div class="rounded border border-line bg-graphite-deeper px-3 py-2">
          <div class="font-mono text-3xs text-text-muted">{{ t('traceability.compMissing') }}</div>
          <div class="font-display text-lg text-amber-300">
            {{ componentMissingTotal }}
          </div>
        </div>
        <div class="rounded border border-line bg-graphite-deeper px-3 py-2">
          <div class="font-mono text-3xs text-text-muted">{{ t('traceability.orphan') }}</div>
          <div class="font-display text-lg text-rose-300">
            {{ orphanTotal }}
          </div>
        </div>
      </div>

      <!-- DAL × Status heatmap -->
      <h3 class="mb-2 font-display text-xs uppercase tracking-wider text-text-secondary">
        {{ t('traceability.heatmapTitle') }}
      </h3>
      <div
        class="mb-4 overflow-x-auto rounded border border-line"
        data-testid="traceability-heatmap"
      >
        <table class="w-full font-mono text-3xs">
          <thead class="bg-graphite-deeper">
            <tr>
              <th class="border-b border-line px-2 py-1 text-left text-text-muted">DAL</th>
              <th
                v-for="s in STATUSES"
                :key="s"
                class="border-b border-line px-2 py-1 text-center text-text-muted"
              >{{ STATUS_LABELS[s] }}</th>
              <th class="border-b border-line px-2 py-1 text-right text-text-muted">{{ t('traceability.severity') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="d in DALS"
              :key="d"
              class="hover:bg-graphite-deeper/40"
            >
              <td class="border-b border-line/40 px-2 py-1 font-semibold text-text-primary">
                DAL-{{ d }}
              </td>
              <td
                v-for="s in STATUSES"
                :key="s"
                class="border-b border-line/40 px-2 py-1 text-center"
                :class="statusClass(traceabilityCellStatus(s))"
              >
                <span class="mr-1 opacity-70">{{ statusSymbol(traceabilityCellStatus(s)) }}</span>
                {{ summary.dal_status_grid[d]?.[s] ?? 0 }}
              </td>
              <td
                class="border-b border-line/40 px-2 py-1 text-right"
                :class="severityColor(dalRowSeverity(d))"
              >{{ dalRowSeverity(d) }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- Top gaps -->
      <h3 class="mb-2 font-display text-xs uppercase tracking-wider text-text-secondary">
        {{ t('traceability.topGaps', { n: summary.top_gaps.length }) }}
      </h3>
      <div class="overflow-x-auto rounded border border-line" data-testid="traceability-gaps">
        <table class="w-full font-mono text-3xs">
          <thead class="bg-graphite-deeper">
            <tr>
              <th class="border-b border-line px-2 py-1 text-left text-text-muted">SR</th>
              <th class="border-b border-line px-2 py-1 text-center text-text-muted">DAL</th>
              <th class="border-b border-line px-2 py-1 text-left text-text-muted">{{ t('traceability.colStatus') }}</th>
              <th class="border-b border-line px-2 py-1 text-right text-text-muted">{{ t('traceability.severity') }}</th>
              <th class="border-b border-line px-2 py-1 text-right text-text-muted">{{ t('traceability.colTests') }}</th>
              <th class="border-b border-line px-2 py-1 text-right text-text-muted">{{ t('traceability.colComponents') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="(gap, i) in summary.top_gaps"
              :key="gap.id"
              :class="i % 2 === 0 ? 'bg-graphite-deep' : 'bg-graphite-deeper/40'"
            >
              <td class="px-2 py-1 text-text-primary">{{ gap.id }}</td>
              <td class="px-2 py-1 text-center text-text-secondary">{{ gap.dal }}</td>
              <td class="px-2 py-1" :class="statusClass(traceabilityCellStatus(gap.status))">
                {{ STATUS_LABELS[gap.status] }}
              </td>
              <td class="px-2 py-1 text-right" :class="severityColor(gap.severity)">
                {{ gap.severity }}
              </td>
              <td class="px-2 py-1 text-right text-text-secondary">
                {{ gap.test_actual.length }}
              </td>
              <td class="px-2 py-1 text-right text-text-secondary">
                {{ gap.component_actual.length }}
              </td>
            </tr>
            <tr v-if="summary.top_gaps.length === 0">
              <td colspan="6" class="px-2 py-3 text-center text-emerald-300">
                {{ t('traceability.noGaps') }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- Orphan @req refs -->
      <details
        v-if="summary.orphan_refs.length > 0"
        class="mt-4 rounded border border-amber-500/40 bg-amber-500/[0.05] px-3 py-2"
        data-testid="traceability-orphan-refs"
      >
        <summary class="cursor-pointer font-mono text-2xs text-amber-300">
          {{ t('traceability.orphanRefs', { n: summary.orphan_refs.length }) }}
        </summary>
        <div class="mt-2 max-h-64 overflow-y-auto font-mono text-3xs">
          <div
            v-for="o in summary.orphan_refs"
            :key="o.sr_id"
            class="mb-2 border-b border-amber-500/20 pb-1"
          >
            <span class="text-amber-200">{{ o.sr_id }}</span>
            <div class="text-text-muted">
              <span v-if="o.in_src.length"> {{ t('traceability.srcPrefix', { files: o.in_src.join(', ') }) }}</span>
              <span v-if="o.in_test.length"> {{ t('traceability.testPrefix', { files: o.in_test.join(', ') }) }}</span>
            </div>
          </div>
        </div>
      </details>

      <p class="mt-3 font-mono text-3xs text-text-muted">
        {{ t('traceability.lastBuild', { x: summary.freshness || t('traceability.unknownBuild') }) }}
      </p>
    </template>
  </section>
</template>
