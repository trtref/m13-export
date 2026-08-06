<script setup lang="ts">
/**
 * Word-Length Analyzer tab — Stevens.G6 fixed-point quantisation.
 *
 * Sweeps a bit-width vector across a reference signal and reports
 * peak / RMS error + saturation count per width. Optional `tolerance`
 * triggers the `recommend_word_length` helper which returns the
 * smallest n_bits that fits the error budget.
 *
 * Backend: POST /api/design/word-length/analyze  (design_tools.py)
 *
 * @req SR-DSN-STEV-G6910-001
 */
import Plotly from 'plotly.js-dist-min'
import { computed, onBeforeUnmount, ref, watch } from 'vue'

import {
  defaultWordLengthRequest,
  type WordLengthResponse,
} from '@/api/designStudio'
import { useDesignStudioStore } from '@/stores/useDesignStudioStore'
import { t } from '@/i18n/useI18n'
import './studio-shared.css'

const store = useDesignStudioStore()
const form = ref(defaultWordLengthRequest())
const bitWidthsCsv = ref(form.value.bit_widths.join(','))
const useTolerance = ref(false)
const toleranceValue = ref(1e-3)

const job = computed(() => store.lastJobFor('word_length'))
const isRunning = computed(() => job.value?.status === 'running')
const result = computed<WordLengthResponse | null>(
  () => (job.value?.result as WordLengthResponse | null) ?? null,
)
const errorText = computed(() => job.value?.error ?? null)

function _parseBitWidths(s: string): number[] {
  return s
    .split(/[,\s]+/)
    .map((x) => x.trim())
    .filter((x) => x.length > 0)
    .map((x) => parseInt(x, 10))
    .filter((x) => Number.isInteger(x) && x >= 2)
}

const parsedBitWidths = computed(() => _parseBitWidths(bitWidthsCsv.value))

const formValid = computed(
  () =>
    form.value.range > 0 &&
    form.value.reference.length > 0 &&
    parsedBitWidths.value.length > 0 &&
    (!useTolerance.value || toleranceValue.value > 0),
)

async function onSubmit(): Promise<void> {
  if (!formValid.value || isRunning.value) return
  await store.submit({
    tool: 'word_length',
    params: {
      ...form.value,
      bit_widths: parsedBitWidths.value,
      tolerance: useTolerance.value ? toleranceValue.value : null,
    },
  })
}

// Plot: peak + RMS error vs n_bits (log-y because error halves per bit).
const plotRoot = ref<HTMLDivElement | null>(null)

function sweepTraces(res: WordLengthResponse): Plotly.Data[] {
  const xs = res.sweep.map((v) => v.n_bits)
  const peak = res.sweep.map((v) => v.peak_error_abs)
  const rms = res.sweep.map((v) => v.rms_error)
  return [
    {
      x: xs,
      y: peak,
      mode: 'lines+markers',
      type: 'scatter',
      name: 'peak abs error',
      line: { color: '#dc2626' },
    },
    {
      x: xs,
      y: rms,
      mode: 'lines+markers',
      type: 'scatter',
      name: 'RMS error',
      line: { color: '#2563eb' },
    },
  ]
}

const plotLayout: Partial<Plotly.Layout> = {
  paper_bgcolor: 'white',
  plot_bgcolor: '#f9fafb',
  font: { family: 'system-ui, sans-serif', size: 11, color: '#1f2937' },
  margin: { l: 56, r: 16, t: 28, b: 48 },
  xaxis: { title: { text: 'n_bits' }, gridcolor: '#e5e7eb' },
  yaxis: {
    title: { text: 'quantisation error' },
    type: 'log',
    gridcolor: '#e5e7eb',
  },
  legend: { orientation: 'h', y: -0.2 },
}

watch(
  result,
  async (res) => {
    if (!res || !plotRoot.value) return
    await Plotly.react(plotRoot.value, sweepTraces(res), plotLayout, {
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
  a.download = `word_length_${job.value.id}.json`
  a.click()
  URL.revokeObjectURL(url)
}
</script>

<template>
  <section class="ds-tab" data-test="word-length-tab">
    <form class="ds-tab__form" @submit.prevent="onSubmit">
      <p class="ds-tab__hint">
        {{ t('designStudio.wlHint') }}
      </p>
      <div class="ds-tab__row">
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.wlBitWidths') }}</span>
          <input
            type="text"
            v-model="bitWidthsCsv"
            placeholder="8,12,16,24"
            data-test="word-length-bit-widths"
          />
        </label>
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.wlRange') }}</span>
          <input
            type="number"
            step="0.01"
            min="0.001"
            v-model.number="form.range"
            data-test="word-length-range"
          />
        </label>
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.wlMaxBits') }}</span>
          <input
            type="number"
            min="2"
            max="64"
            v-model.number="form.max_bits"
            data-test="word-length-max-bits"
          />
        </label>
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.wlSampleCount') }}</span>
          <input
            type="number"
            :value="form.reference.length"
            readonly
            data-test="word-length-sample-count"
          />
        </label>
      </div>
      <div class="ds-tab__row">
        <label class="ds-tab__field">
          <span class="ds-tab__label">
            <input
              type="checkbox"
              v-model="useTolerance"
              data-test="word-length-use-tolerance"
            />
            {{ t('designStudio.wlComputeRecommended') }}
          </span>
          <input
            v-if="useTolerance"
            type="number"
            step="0.0001"
            min="0.000001"
            v-model.number="toleranceValue"
            data-test="word-length-tolerance"
          />
        </label>
      </div>
      <div class="ds-tab__actions">
        <button
          type="submit"
          class="ds-tab__btn"
          :disabled="!formValid || isRunning"
          data-test="word-length-submit"
        >
          {{ isRunning ? t('designStudio.wlAnalysing') : t('designStudio.wlAnalyse') }}
        </button>
        <button
          v-if="result"
          type="button"
          class="ds-tab__btn ds-tab__btn--ghost"
          data-test="word-length-export"
          @click="onExport"
        >
          {{ t('designStudio.export') }}
        </button>
      </div>
      <div v-if="job" class="ds-tab__progress" data-test="word-length-progress">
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

    <section
      v-if="errorText"
      class="ds-tab__error"
      data-test="word-length-error"
    >
      <strong>{{ t('designStudio.serverRejected') }}</strong>
      <pre>{{ errorText }}</pre>
    </section>

    <section v-if="result" class="ds-tab__result" data-test="word-length-result">
      <div ref="plotRoot" class="ds-tab__plot" data-test="word-length-plot"></div>
      <div class="ds-tab__sidebar">
        <dl v-if="result.recommended_bits !== undefined" class="ds-tab__metrics">
          <dt>{{ t('designStudio.wlRecommendedBits') }}</dt>
          <dd data-test="word-length-recommended">
            {{ result.recommended_bits }}
          </dd>
          <dt>{{ t('designStudio.wlToleranceUsed') }}</dt>
          <dd>{{ (result.tolerance ?? 0).toExponential(3) }}</dd>
        </dl>
        <table class="ds-tab__table" data-test="word-length-table">
          <thead>
            <tr>
              <th>n_bits</th>
              <th>{{ t('designStudio.wlPeakErr') }}</th>
              <th>RMS err</th>
              <th>{{ t('designStudio.wlSat') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="v in result.sweep" :key="v.n_bits">
              <td>{{ v.n_bits }}</td>
              <td>{{ v.peak_error_abs.toExponential(2) }}</td>
              <td>{{ v.rms_error.toExponential(2) }}</td>
              <td>{{ v.saturation_count }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </section>
</template>
