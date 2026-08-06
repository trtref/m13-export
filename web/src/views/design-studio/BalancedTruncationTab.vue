<script setup lang="ts">
/**
 * Balanced Truncation tab — Stevens.G10 Moore (1981) reduction.
 *
 * Reduces a full-order LTI plant to `target_order` while preserving the
 * dominant Hankel singular values, and surfaces the resulting H∞
 * approximation error so the operator can pick a truncation that meets
 * their tolerance.
 *
 * Backend: POST /api/design/balanced-trunc/reduce  (design_tools.py)
 *
 * @req SR-DSN-STEV-G6910-001
 */
import Plotly from 'plotly.js-dist-min'
import { computed, onBeforeUnmount, ref, watch } from 'vue'

import {
  defaultBalancedTruncRequest,
  type BalancedTruncResponse,
} from '@/api/designStudio'
import { useDesignStudioStore } from '@/stores/useDesignStudioStore'
import { t } from '@/i18n/useI18n'
import './studio-shared.css'

const store = useDesignStudioStore()
const form = ref(defaultBalancedTruncRequest())

const job = computed(() => store.lastJobFor('truncation'))
const isRunning = computed(() => job.value?.status === 'running')
const result = computed<BalancedTruncResponse | null>(
  () => (job.value?.result as BalancedTruncResponse | null) ?? null,
)
const errorText = computed(() => job.value?.error ?? null)

const fullOrder = computed(() => form.value.A.length)

const formValid = computed(
  () =>
    form.value.target_order >= 1 &&
    form.value.target_order <= fullOrder.value &&
    form.value.stability_tol > 0 &&
    form.value.min_hankel_sv > 0,
)

async function onSubmit(): Promise<void> {
  if (!formValid.value || isRunning.value) return
  await store.submit({ tool: 'truncation', params: { ...form.value } })
}

// Plot: Hankel singular values as a stem-style bar chart. The cut-off
// at `target_order` is highlighted so the operator sees which modes
// were dropped.
const plotRoot = ref<HTMLDivElement | null>(null)

function hsvTraces(res: BalancedTruncResponse): Plotly.Data[] {
  const xs = res.hankel_singular_values.map((_, i) => `σ${i + 1}`)
  const colors = res.hankel_singular_values.map((_, i) =>
    i < res.reduced_order ? '#2563eb' : '#94a3b8',
  )
  return [
    {
      x: xs,
      y: res.hankel_singular_values,
      type: 'bar',
      name: 'Hankel σ',
      marker: { color: colors },
    },
  ]
}

const plotLayout: Partial<Plotly.Layout> = {
  paper_bgcolor: 'white',
  plot_bgcolor: '#f9fafb',
  font: { family: 'system-ui, sans-serif', size: 11, color: '#1f2937' },
  margin: { l: 56, r: 16, t: 28, b: 48 },
  xaxis: { title: { text: 'index' }, gridcolor: '#e5e7eb' },
  yaxis: {
    title: { text: 'σ (log)' },
    type: 'log',
    gridcolor: '#e5e7eb',
  },
  legend: { orientation: 'h', y: -0.2 },
}

watch(
  result,
  async (res) => {
    if (!res || !plotRoot.value) return
    await Plotly.react(plotRoot.value, hsvTraces(res), plotLayout, {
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
  a.download = `balanced_trunc_${job.value.id}.json`
  a.click()
  URL.revokeObjectURL(url)
}
</script>

<template>
  <section class="ds-tab" data-test="truncation-tab">
    <form class="ds-tab__form" @submit.prevent="onSubmit">
      <p class="ds-tab__hint">
        {{ t('designStudio.btHint') }}
      </p>
      <div class="ds-tab__row">
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.btFullOrder') }}</span>
          <input type="number" :value="fullOrder" readonly />
        </label>
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.btTargetOrder') }}</span>
          <input
            type="number"
            min="1"
            :max="fullOrder"
            v-model.number="form.target_order"
            data-test="truncation-target-order"
          />
        </label>
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.btStabilityTol') }}</span>
          <input
            type="number"
            step="1e-10"
            min="1e-15"
            v-model.number="form.stability_tol"
            data-test="truncation-stability-tol"
          />
        </label>
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.btMinHankel') }}</span>
          <input
            type="number"
            step="1e-13"
            min="1e-18"
            v-model.number="form.min_hankel_sv"
            data-test="truncation-min-hsv"
          />
        </label>
      </div>
      <div class="ds-tab__actions">
        <button
          type="submit"
          class="ds-tab__btn"
          :disabled="!formValid || isRunning"
          data-test="truncation-submit"
        >
          {{ isRunning ? t('designStudio.btReducing') : t('designStudio.btReduce') }}
        </button>
        <button
          v-if="result"
          type="button"
          class="ds-tab__btn ds-tab__btn--ghost"
          data-test="truncation-export"
          @click="onExport"
        >
          {{ t('designStudio.export') }}
        </button>
      </div>
      <div v-if="job" class="ds-tab__progress" data-test="truncation-progress">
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
      data-test="truncation-error"
    >
      <strong>{{ t('designStudio.serverRejected') }}</strong>
      <pre>{{ errorText }}</pre>
    </section>

    <section v-if="result" class="ds-tab__result" data-test="truncation-result">
      <div ref="plotRoot" class="ds-tab__plot" data-test="truncation-plot"></div>
      <div class="ds-tab__sidebar">
        <dl class="ds-tab__metrics">
          <dt>{{ t('designStudio.btReducedOrder') }}</dt>
          <dd data-test="truncation-reduced-order">{{ result.reduced_order }}</dd>
          <dt>{{ t('designStudio.btOriginalOrder') }}</dt>
          <dd>{{ result.original_order }}</dd>
          <dt>{{ t('designStudio.btHinfError') }}</dt>
          <dd data-test="truncation-error-h-inf">
            {{ result.approximation_error_h_inf.toExponential(3) }}
          </dd>
        </dl>
        <table class="ds-tab__table" data-test="truncation-hsv-table">
          <thead>
            <tr>
              <th>i</th>
              <th>σ_i</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="(s, i) in result.hankel_singular_values"
              :key="`hsv-${i}`"
            >
              <td>{{ i + 1 }}</td>
              <td>{{ s.toExponential(3) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </section>
</template>
