<script setup lang="ts">
/**
 * LTR Recovery tab — Stevens.G2 Doyle-Stein loop transfer recovery.
 *
 * Asks the operator for the full LTR spec (plant + LQR Q/R + Kalman
 * Q_w/R_v + recovery weight ρ) and renders the gain matrices K, L plus
 * the DARE iteration / residual counters returned by the server.
 *
 * Backend: POST /api/design/ltr/recover  (design_tools.py)
 *
 * @req SR-DSN-STEV-G234-001
 */
import Plotly from 'plotly.js-dist-min'
import { computed, onBeforeUnmount, ref, watch } from 'vue'

import { defaultLtrRequest, type LtrResponse } from '@/api/designStudio'
import { useDesignStudioStore } from '@/stores/useDesignStudioStore'
import { t } from '@/i18n/useI18n'
import './studio-shared.css'

const store = useDesignStudioStore()
const form = ref(defaultLtrRequest())

const job = computed(() => store.lastJobFor('ltr'))
const isRunning = computed(() => job.value?.status === 'running')
const result = computed<LtrResponse | null>(
  () => (job.value?.result as LtrResponse | null) ?? null,
)
const errorText = computed(() => job.value?.error ?? null)

// Validate every matrix exists + is rectangular.
function _rect(m: number[][]): boolean {
  if (m.length === 0) return false
  const n = m[0]?.length ?? 0
  return n > 0 && m.every((row) => row.length === n)
}

const formValid = computed(
  () =>
    _rect(form.value.A) &&
    _rect(form.value.B) &&
    _rect(form.value.C) &&
    _rect(form.value.Q_lqr) &&
    _rect(form.value.R_lqr) &&
    _rect(form.value.Q_w) &&
    _rect(form.value.R_v) &&
    form.value.rho >= 0,
)

async function onSubmit(): Promise<void> {
  if (!formValid.value || isRunning.value) return
  await store.submit({ tool: 'ltr', params: { ...form.value } })
}

// Plot: ρ-sweep is too expensive (would need many backend calls), so
// we visualise the recovered K gain row + the Kalman gain L row as
// stem plots — gives a quick visual sanity-check of magnitude scaling.
const plotRoot = ref<HTMLDivElement | null>(null)

function gainTraces(res: LtrResponse): Plotly.Data[] {
  const kRow = res.K[0] ?? []
  const lCol = res.L.map((row) => row[0] ?? 0)
  return [
    {
      x: kRow.map((_, i) => `K[0,${i}]`),
      y: kRow,
      type: 'bar',
      name: 'Control gain K (row 0)',
      marker: { color: '#2563eb' },
    },
    {
      x: lCol.map((_, i) => `L[${i},0]`),
      y: lCol,
      type: 'bar',
      name: 'Filter gain L (col 0)',
      marker: { color: '#16a34a' },
    },
  ]
}

const plotLayout: Partial<Plotly.Layout> = {
  paper_bgcolor: 'white',
  plot_bgcolor: '#f9fafb',
  font: { family: 'system-ui, sans-serif', size: 11, color: '#1f2937' },
  margin: { l: 56, r: 16, t: 28, b: 60 },
  xaxis: { gridcolor: '#e5e7eb' },
  yaxis: { title: { text: 'gain' }, gridcolor: '#e5e7eb' },
  barmode: 'group',
  legend: { orientation: 'h', y: -0.2 },
}

watch(
  result,
  async (res) => {
    if (!res || !plotRoot.value) return
    await Plotly.react(plotRoot.value, gainTraces(res), plotLayout, {
      displaylogo: false,
      responsive: true,
    })
  },
  { flush: 'post' },
)

onBeforeUnmount(() => {
  if (plotRoot.value) Plotly.purge(plotRoot.value)
})

function onExport(): void {
  if (!job.value) return
  const blob = store.exportResult(job.value.id)
  if (!blob) return
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `ltr_${job.value.id}.json`
  a.click()
  URL.revokeObjectURL(url)
}

function matrixDisplay(m: number[][]): string {
  return m
    .map((row) => row.map((v) => v.toFixed(4).padStart(10)).join(' '))
    .join('\n')
}
</script>

<template>
  <section class="ds-tab" data-test="ltr-tab">
    <form class="ds-tab__form" @submit.prevent="onSubmit">
      <p class="ds-tab__hint">
        {{ t('designStudio.ltrHint') }}
      </p>
      <div class="ds-tab__row">
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.ltrRecoveryWeight') }}</span>
          <input
            type="range"
            min="0"
            max="10"
            step="0.01"
            v-model.number="form.rho"
            data-test="ltr-rho-slider"
          />
          <output class="ds-tab__output">{{ form.rho.toFixed(3) }}</output>
        </label>
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.ltrPlantOrder') }}</span>
          <input type="number" :value="form.A.length" readonly />
        </label>
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.ltrInputs') }}</span>
          <input type="number" :value="form.B[0]?.length ?? 0" readonly />
        </label>
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.ltrOutputs') }}</span>
          <input type="number" :value="form.C.length" readonly />
        </label>
      </div>
      <details class="ds-tab__details">
        <summary>{{ t('designStudio.ltrPlantPreview') }}</summary>
        <pre class="ds-tab__matrix">{{ matrixDisplay(form.A) }}</pre>
      </details>
      <div class="ds-tab__actions">
        <button
          type="submit"
          class="ds-tab__btn"
          :disabled="!formValid || isRunning"
          data-test="ltr-submit"
        >
          {{ isRunning ? t('designStudio.ltrRecovering') : t('designStudio.ltrRecover') }}
        </button>
        <button
          v-if="result"
          type="button"
          class="ds-tab__btn ds-tab__btn--ghost"
          data-test="ltr-export"
          @click="onExport"
        >
          {{ t('designStudio.export') }}
        </button>
      </div>
      <div v-if="job" class="ds-tab__progress" data-test="ltr-progress">
        <div
          class="ds-tab__progress-bar"
          :style="{ width: `${job.progress}%` }"
          :class="{
            'ds-tab__progress-bar--done': job.status === 'completed',
            'ds-tab__progress-bar--err': job.status === 'failed',
          }"
        ></div>
      </div>
    </form>

    <section v-if="errorText" class="ds-tab__error" data-test="ltr-error">
      <strong>{{ t('designStudio.serverRejected') }}</strong>
      <pre>{{ errorText }}</pre>
    </section>

    <section v-if="result" class="ds-tab__result" data-test="ltr-result">
      <div ref="plotRoot" class="ds-tab__plot" data-test="ltr-plot"></div>
      <div class="ds-tab__sidebar">
        <dl class="ds-tab__metrics">
          <dt>{{ t('designStudio.ltrControlIters') }}</dt>
          <dd data-test="ltr-control-iters">{{ result.control_dare_iters }}</dd>
          <dt>{{ t('designStudio.ltrFilterIters') }}</dt>
          <dd data-test="ltr-filter-iters">{{ result.filter_dare_iters }}</dd>
          <dt>{{ t('designStudio.ltrControlResidual') }}</dt>
          <dd>{{ result.control_residual.toExponential(3) }}</dd>
          <dt>{{ t('designStudio.ltrFilterResidual') }}</dt>
          <dd>{{ result.filter_residual.toExponential(3) }}</dd>
          <dt>{{ t('designStudio.ltrRhoUsed') }}</dt>
          <dd>{{ result.rho.toFixed(4) }}</dd>
        </dl>
        <details class="ds-tab__details">
          <summary>{{ t('designStudio.ltrMatrixK') }}</summary>
          <pre class="ds-tab__matrix">{{ matrixDisplay(result.K) }}</pre>
        </details>
        <details class="ds-tab__details">
          <summary>{{ t('designStudio.ltrMatrixL') }}</summary>
          <pre class="ds-tab__matrix">{{ matrixDisplay(result.L) }}</pre>
        </details>
      </div>
    </section>
  </section>
</template>

